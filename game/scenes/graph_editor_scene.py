"""Dev-only street-graph editor: fix the network by hand, on the real map.

Launch with `python game/main.py --edit`. Nodes and edges are drawn over the NYC
map; you drag nodes onto the streets you want, wire them together, and every edge
is re-routed along the drawn roads (A* over nav_cost.png) so the geometry always
follows real streets. Saving writes content/traffic_map.json in place — the same
file the generator produces, so either workflow can be used.

Controls
  left-drag node ....... move it (snaps to the nearest road pixel)
  left-drag map ........ pan            wheel / +- ... zoom
  click node ........... select         click edge .... select
  double-click map ..... add a node at that point (snapped)
  E .................... start/finish an edge between two selected nodes
  DEL / X .............. delete selection (node takes its edges with it)
  K .................... cycle node kind (intersection/subway/bus/gate/zone)
  Z .................... cycle zone type on a zone node
  R .................... re-route selected edge   ·   SHIFT+R re-route all
  S .................... save to content/traffic_map.json
  ESC .................. quit the editor
"""
import json
import math
import os

import pygame

import content
import hoods
import map_view as mv
import nav
import traffic
import traffic_view as tv
import ui
from engine import config
from scenes.base import GameScene

VP = (0, 30, config.SCREEN_W, 512)
KINDS = ("intersection", "subway", "bus", "gate", "zone")
ZONE_TYPES = ("office", "food", "park", "tourist", "residential")
KIND_COLOR = {"intersection": (235, 235, 235), "subway": (255, 140, 60),
              "bus": (90, 170, 255), "gate": (200, 200, 200), "zone": (90, 225, 120)}
DEFAULTS = {
    "subway": {"riders_per_train": 30, "headway_min": 7, "label": "New Station"},
    "bus": {"riders_per_bus": 8, "headway_min": 12},
    "gate": {"walkons_per_hour": 20},
    "zone": {"zone": "office", "size": 1.0},
}


class GraphEditorScene(GameScene):
    def __init__(self, game, run):
        super().__init__(game, run)
        self.raw = json.loads(json.dumps(content.traffic_map()))  # deep copy
        self.nodes = self.raw["nodes"]
        self.edges = self.raw["edges"]
        self.map_img = mv.load_map(game.assets)
        self.cam = mv.Camera(VP, mv.world_size())
        self.nav = nav.load()
        self.sel_node = None
        self.sel_edge = None
        self.link_from = None
        self.msg = "Drag nodes onto streets. E link · DEL remove · R reroute · S save"
        self.dirty = False
        self._drag = None
        self._last_click = (0.0, None)
        self.t = 0.0

    # ---- geometry ----
    def _screen(self, nid):
        return self.cam.world_to_screen(*self.nodes[nid]["pos"])

    def _node_at(self, pos, r=11):
        for nid in self.nodes:
            sx, sy = self._screen(nid)
            if (pos[0] - sx) ** 2 + (pos[1] - sy) ** 2 <= r * r:
                return nid
        return None

    def _edge_at(self, pos, tol=6):
        world = self.cam.screen_to_world(*pos)
        best, bi = tol / max(1e-6, self.cam.zoom), None
        for i, e in enumerate(self.edges):
            line = self._edge_line(e)
            d, _ = traffic._dist_to_edge(line, world)
            if d < best:
                best, bi = d, i
        return bi

    def _edge_line(self, e):
        return [tuple(self.nodes[e["a"]]["pos"])] + \
               [tuple(p) for p in e.get("via", [])] + \
               [tuple(self.nodes[e["b"]]["pos"])]

    def _new_id(self, kind):
        stem = {"intersection": "x", "subway": "sub", "bus": "bus",
                "gate": "gate", "zone": "z"}[kind]
        i = 1
        while f"{stem}_new{i}" in self.nodes:
            i += 1
        return f"{stem}_new{i}"

    # ---- editing ----
    def _reroute(self, e):
        via = nav.route(self.nav, self.nodes[e["a"]]["pos"], self.nodes[e["b"]]["pos"])
        if via is None:
            e.pop("via", None)
            return False
        if via:
            e["via"] = via
        else:
            e.pop("via", None)
        return True

    def _reroute_touching(self, nid):
        for e in self.edges:
            if e["a"] == nid or e["b"] == nid:
                self._reroute(e)

    def _add_node(self, screen_pos):
        world = self.cam.screen_to_world(*screen_pos)
        p = nav.snap_to_road(self.nav, world)
        nid = self._new_id("intersection")
        self.nodes[nid] = {"pos": [int(p[0]), int(p[1])], "kind": "intersection"}
        self.sel_node, self.sel_edge = nid, None
        self.dirty = True
        self.msg = f"added {nid}"

    def _delete_selection(self):
        if self.sel_edge is not None:
            self.edges.pop(self.sel_edge)
            self.sel_edge = None
            self.dirty = True
            self.msg = "edge deleted"
        elif self.sel_node:
            nid = self.sel_node
            self.edges[:] = [e for e in self.edges if nid not in (e["a"], e["b"])]
            self.nodes.pop(nid, None)
            self.sel_node = None
            self.dirty = True
            self.msg = f"deleted {nid} and its edges"

    def _toggle_link(self):
        if not self.sel_node:
            return
        if self.link_from is None:
            self.link_from = self.sel_node
            self.msg = f"linking from {self.link_from} — select the other end, press E"
        elif self.link_from == self.sel_node:
            self.link_from = None
            self.msg = "link cancelled"
        else:
            a, b = self.link_from, self.sel_node
            if not any({e["a"], e["b"]} == {a, b} for e in self.edges):
                e = {"a": a, "b": b}
                self._reroute(e)
                self.edges.append(e)
                self.dirty = True
                self.msg = f"linked {a} <-> {b}"
            else:
                self.msg = "those are already linked"
            self.link_from = None

    def _cycle_kind(self):
        if not self.sel_node:
            return
        rec = self.nodes[self.sel_node]
        kind = KINDS[(KINDS.index(rec["kind"]) + 1) % len(KINDS)]
        pos = rec["pos"]
        self.nodes[self.sel_node] = {"pos": pos, "kind": kind, **DEFAULTS.get(kind, {})}
        self.dirty = True
        self.msg = f"{self.sel_node} is now {kind}"

    def _cycle_zone(self):
        rec = self.nodes.get(self.sel_node or "")
        if not rec or rec["kind"] != "zone":
            return
        rec["zone"] = ZONE_TYPES[(ZONE_TYPES.index(rec.get("zone", "office")) + 1)
                                 % len(ZONE_TYPES)]
        self.dirty = True
        self.msg = f"{self.sel_node} zone = {rec['zone']}"

    def _save(self):
        problems = traffic.validate_graph(self.raw)
        if problems:
            self.msg = "NOT saved — " + problems[0]
            return
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__)))), "content", "traffic_map.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self.raw, f, indent=2)
        traffic.reset_caches()
        content._cache.pop("traffic_map", None)
        self.dirty = False
        self.msg = f"saved {len(self.nodes)} nodes / {len(self.edges)} edges"

    # ---- input ----
    def on_input(self, input_state):
        cur, prev = input_state, self.prev_input
        if ui.just_pressed(prev, cur, pygame.K_ESCAPE):
            self.game.running = False
            return
        if cur.wheel and pygame.Rect(VP).collidepoint(cur.mouse_pos):
            self.cam.zoom_by(1.15 ** cur.wheel, cur.mouse_pos)
        if ui.just_pressed(prev, cur, pygame.K_EQUALS):
            self.cam.zoom_by(1.25)
        if ui.just_pressed(prev, cur, pygame.K_MINUS):
            self.cam.zoom_by(0.8)
        if ui.just_pressed(prev, cur, pygame.K_e):
            self._toggle_link()
        if ui.just_pressed(prev, cur, pygame.K_DELETE) or ui.just_pressed(prev, cur, pygame.K_x):
            self._delete_selection()
        if ui.just_pressed(prev, cur, pygame.K_k):
            self._cycle_kind()
        if ui.just_pressed(prev, cur, pygame.K_z):
            self._cycle_zone()
        if ui.just_pressed(prev, cur, pygame.K_s):
            self._save()
        if ui.just_pressed(prev, cur, pygame.K_r):
            shift = cur.is_down(pygame.K_LSHIFT) or cur.is_down(pygame.K_RSHIFT)
            if shift:
                ok = sum(self._reroute(e) for e in self.edges)
                self.msg = f"re-routed {ok}/{len(self.edges)} edges along streets"
            elif self.sel_edge is not None:
                self._reroute(self.edges[self.sel_edge])
                self.msg = "edge re-routed"
            self.dirty = True

        left = cur.mouse_pressed[0]
        press = left and not prev.mouse_pressed[0]
        release = not left and prev.mouse_pressed[0]

        if press and pygame.Rect(VP).collidepoint(cur.mouse_pos):
            hit = self._node_at(cur.mouse_pos)
            now = pygame.time.get_ticks() / 1000.0
            dbl = (now - self._last_click[0] < 0.35
                   and self._last_click[1] is not None
                   and math.dist(self._last_click[1], cur.mouse_pos) < 8)
            self._last_click = (now, cur.mouse_pos)
            if hit:
                self.sel_node, self.sel_edge = hit, None
                self._drag = {"node": hit, "moved": 0}
            elif dbl:
                self._add_node(cur.mouse_pos)
            else:
                ei = self._edge_at(cur.mouse_pos)
                if ei is not None:
                    self.sel_edge, self.sel_node = ei, None
                else:
                    self._drag = {"last": cur.mouse_pos}
        elif left and self._drag and "node" in self._drag:
            world = self.cam.screen_to_world(*cur.mouse_pos)
            p = nav.snap_to_road(self.nav, world)
            self.nodes[self._drag["node"]]["pos"] = [int(p[0]), int(p[1])]
            self._drag["moved"] += 1
            self.dirty = True
        elif left and self._drag and "last" in self._drag:
            dx = cur.mouse_pos[0] - self._drag["last"][0]
            dy = cur.mouse_pos[1] - self._drag["last"][1]
            self.cam.pan(dx, dy)
            self._drag["last"] = cur.mouse_pos
        elif release:
            if self._drag and self._drag.get("node") and self._drag["moved"]:
                self._reroute_touching(self._drag["node"])
                self.msg = f"moved {self._drag['node']} — edges re-routed"
            self._drag = None

    def update(self, dt):
        self.t += dt

    # ---- render ----
    def render(self, surface):
        a = self.game.assets
        surface.fill((12, 14, 18))
        clip = surface.get_clip()
        surface.set_clip(pygame.Rect(VP))
        mv.draw_map(surface, self.map_img, self.cam)
        s, ox, oy = self.cam.transform()

        for i, e in enumerate(self.edges):
            pts = [(int(x * s + ox), int(y * s + oy)) for x, y in self._edge_line(e)]
            if len(pts) < 2:
                continue
            sel = i == self.sel_edge
            pygame.draw.lines(surface, (255, 220, 60) if sel else (225, 70, 60),
                              False, pts, 4 if sel else 2)
        for nid, rec in self.nodes.items():
            sx, sy = self._screen(nid)
            if not pygame.Rect(VP).inflate(40, 40).collidepoint(sx, sy):
                continue
            sx, sy = int(sx), int(sy)
            r = 7 if nid == self.sel_node else 5
            pygame.draw.circle(surface, (10, 10, 14), (sx, sy), r + 2)
            pygame.draw.circle(surface, KIND_COLOR[rec["kind"]], (sx, sy), r)
            if nid == self.link_from:
                pygame.draw.circle(surface, ui.GOOD, (sx, sy), r + 6, 2)
            if nid == self.sel_node:
                pygame.draw.circle(surface, ui.ACCENT, (sx, sy), r + 5, 2)
                ui.text(surface, a, nid, (sx, sy - 22), size=12,
                        color=ui.ACCENT, center=True)
        surface.set_clip(clip)

        ui.panel(surface, (0, 0, config.SCREEN_W, 28), (16, 18, 24))
        ui.text(surface, a, "GRAPH EDITOR" + ("  *unsaved" if self.dirty else ""),
                (10, 6), size=16, color=ui.WARN if self.dirty else ui.ACCENT)
        ui.text(surface, a, f"{len(self.nodes)} nodes  {len(self.edges)} edges",
                (240, 8), size=13, color=ui.DIM)
        ui.text(surface, a, "S save · ESC quit", (config.SCREEN_W - 190, 8),
                size=13, color=ui.DIM)

        ui.panel(surface, (0, 542, config.SCREEN_W, 58), (16, 18, 24))
        ui.text(surface, a, self.msg, (10, 548), size=14, color=ui.WHITE)
        sel = self.nodes.get(self.sel_node or "")
        detail = ""
        if sel:
            detail = f"{self.sel_node}  {sel['kind']}"
            if sel["kind"] == "zone":
                detail += f" ({sel.get('zone')})"
            detail += f"  @{sel['pos'][0]},{sel['pos'][1]}  ·  {hoods.describe(sel['pos'])}"
        elif self.sel_edge is not None:
            e = self.edges[self.sel_edge]
            detail = f"edge {e['a']} <-> {e['b']}  ·  {len(e.get('via', []))} waypoints"
        ui.text(surface, a, detail, (10, 570), size=13, color=ui.ACCENT)
        ui.text(surface, a, "dbl-click add · drag move · E link · DEL del · K kind · Z zone · R reroute",
                (10, 586), size=11, color=ui.DIM)

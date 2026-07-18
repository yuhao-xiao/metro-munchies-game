"""NYC map image + a pan/zoom camera for the location and live-map views.

World space = the stylized map image's pixels (game/assets/images/map/nyc_map.png,
see content/generate_traffic_map.py and game/assets/stylize_map.py). A Camera maps
world -> a screen viewport via a zoom + center and produces the same
(scale, ox, oy) transform tuple the traffic overlay already consumes, so the
heatmap, dots and pins pan and zoom with the map for free.
"""
import pygame

import content

# deep-water fill for letterbox around the map
LETTERBOX = (18, 34, 54)


def load_map(assets):
    """The stylized map Surface, cached by AssetStore (path from traffic_map meta)."""
    rel = content.traffic_map()["meta"].get("map_image", "assets/images/map/nyc_map.png")
    return assets.image(content.asset_path(rel))


def world_size():
    m = content.traffic_map()["meta"]
    return (m["world_w"], m["world_h"])


def _clamp(v, lo, hi):
    return lo if v < lo else hi if v > hi else v


class Camera:
    """Maps world pixels to a screen viewport rect via zoom + center point."""

    def __init__(self, viewport, world, max_zoom_mult=4.0):
        self.vp = pygame.Rect(viewport)
        self.world_w, self.world_h = world
        self.fit_zoom = min(self.vp.w / self.world_w, self.vp.h / self.world_h)
        self.min_zoom = self.fit_zoom
        self.max_zoom = self.fit_zoom * max_zoom_mult
        self.zoom = self.fit_zoom
        self.cx, self.cy = self.world_w / 2, self.world_h / 2
        self._clamp_center()

    def transform(self):
        s = self.zoom
        return (s, self.vp.centerx - self.cx * s, self.vp.centery - self.cy * s)

    def world_to_screen(self, x, y):
        s, ox, oy = self.transform()
        return (x * s + ox, y * s + oy)

    def screen_to_world(self, sx, sy):
        s, ox, oy = self.transform()
        return ((sx - ox) / s, (sy - oy) / s)

    def focus(self, bbox, pad=1.35):
        """Frame a world bbox (x0, y0, x1, y1) in the viewport."""
        x0, y0, x1, y1 = bbox
        w, h = max(1.0, x1 - x0) * pad, max(1.0, y1 - y0) * pad
        self.zoom = _clamp(min(self.vp.w / w, self.vp.h / h), self.min_zoom, self.max_zoom)
        self.cx, self.cy = (x0 + x1) / 2, (y0 + y1) / 2
        self._clamp_center()

    def pan(self, dx_screen, dy_screen):
        self.cx -= dx_screen / self.zoom
        self.cy -= dy_screen / self.zoom
        self._clamp_center()

    def zoom_by(self, factor, focus_screen=None):
        fx, fy = focus_screen if focus_screen else self.vp.center
        wx, wy = self.screen_to_world(fx, fy)
        self.zoom = _clamp(self.zoom * factor, self.min_zoom, self.max_zoom)
        s = self.zoom
        self.cx = wx - (fx - self.vp.centerx) / s
        self.cy = wy - (fy - self.vp.centery) / s
        self._clamp_center()

    def _clamp_center(self):
        halfw, halfh = self.vp.w / (2 * self.zoom), self.vp.h / (2 * self.zoom)
        self.cx = self.world_w / 2 if self.world_w <= 2 * halfw \
            else _clamp(self.cx, halfw, self.world_w - halfw)
        self.cy = self.world_h / 2 if self.world_h <= 2 * halfh \
            else _clamp(self.cy, halfh, self.world_h - halfh)


def draw_map(surface, map_img, camera):
    """Blit only the visible slice of the map, scaled to the camera's zoom.

    Scaling just the visible subsurface keeps this cheap regardless of zoom.
    """
    surface.fill(LETTERBOX, camera.vp)
    s = camera.zoom
    wx0, wy0 = camera.screen_to_world(camera.vp.x, camera.vp.y)
    wx1, wy1 = camera.screen_to_world(camera.vp.right, camera.vp.bottom)
    ix0, iy0 = max(0, int(wx0)), max(0, int(wy0))
    ix1 = min(map_img.get_width(), int(wx1) + 1)
    iy1 = min(map_img.get_height(), int(wy1) + 1)
    if ix1 <= ix0 or iy1 <= iy0:
        return
    sub = map_img.subsurface(pygame.Rect(ix0, iy0, ix1 - ix0, iy1 - iy0))
    dw, dh = max(1, int((ix1 - ix0) * s)), max(1, int((iy1 - iy0) * s))
    scaled = pygame.transform.scale(sub, (dw, dh))
    sx, sy = camera.world_to_screen(ix0, iy0)
    surface.blit(scaled, (int(sx), int(sy)))

"""Thin drawing + input-edge helpers shared by the UI scenes.

The engine's renderer.draw() handles only the entity sprite layer. Menus,
tickets, timers, negotiation dialogs and the map all draw their own text and
panels through these helpers. InputState is a held-state snapshot, so scenes
keep the previous snapshot and use `just_pressed` / `mouse_just_clicked` to turn
held state into single-press edges.
"""

import pygame

from engine.assets import AssetStore

# shared palette (loose match to the game's warm street-food look)
WHITE = (240, 236, 228)
DIM = (150, 146, 138)
PANEL = (36, 24, 32)  # near-black plum, echoing the sprite outline color
PANEL_HI = (58, 42, 52)
ACCENT = (240, 190, 90)  # gold = money
GOOD = (120, 200, 110)  # green = go / fresh
WARN = (235, 200, 90)  # yellow = caution
BAD = (225, 90, 80)  # red = urgent / stop


def text(
    surface: pygame.Surface,
    assets: AssetStore,
    s: str,
    pos: tuple[int, int],
    size: int = 20,
    color=WHITE,
    center: bool = False,
) -> pygame.Rect:
    img = assets.font(size).render(s, True, color)
    rect = img.get_rect()
    if center:
        rect.center = pos
    else:
        rect.topleft = pos
    surface.blit(img, rect)
    return rect


def wrap_text_lines(s: str, font: pygame.font.Font, max_width: int) -> list[str]:
    """Wrap text to fit a pixel width, splitting long words when needed."""
    if max_width <= 0:
        return [s]

    def split_word(word: str) -> list[str]:
        out, cur = [], ""
        for ch in word:
            nxt = cur + ch
            if cur and font.size(nxt)[0] > max_width:
                out.append(cur)
                cur = ch
            else:
                cur = nxt
        if cur:
            out.append(cur)
        return out or [""]

    lines: list[str] = []
    for raw in s.splitlines() or [""]:
        line = ""
        for word in raw.split(" "):
            if not word:
                candidate = line + " "
                if font.size(candidate)[0] <= max_width:
                    line = candidate
                continue
            pieces = split_word(word) if font.size(word)[0] > max_width else [word]
            for piece in pieces:
                candidate = piece if not line else f"{line} {piece}"
                if font.size(candidate)[0] <= max_width:
                    line = candidate
                else:
                    if line:
                        lines.append(line)
                    line = piece
        lines.append(line)
    return lines


def chat_log_lines(
    chat: list[tuple[str, str]], font: pygame.font.Font, max_width: int, max_lines: int
) -> list[tuple[str, str]]:
    """Flatten a haggle transcript into the last `max_lines` wrapped display
    lines, each tagged with its speaker ("you"/"them"/"system") for colouring.
    Shared by the supply and service haggle overlays."""
    lines = []
    for speaker, msg in chat:
        prefix = {"you": "You: ", "them": "", "system": "* "}[speaker]
        for line in wrap_text_lines(f"{prefix}{msg}", font, max_width):
            lines.append((speaker, line))
    return lines[-max_lines:]


def clipped_text(s: str, font: pygame.font.Font, max_width: int) -> str:
    """Keep the rightmost part of one-line input visible inside a fixed field."""
    if font.size(s)[0] <= max_width:
        return s
    prefix = "..."
    out = s
    while out and font.size(prefix + out)[0] > max_width:
        out = out[1:]
    return prefix + out if out else prefix


def wrapped_text(
    surface: pygame.Surface,
    assets: AssetStore,
    s: str,
    rect,
    size: int = 20,
    color=WHITE,
    line_gap: int = 2,
    max_lines: int | None = None,
) -> int:
    """Draw wrapped text inside rect. Returns the next y position after drawing."""
    r = pygame.Rect(rect)
    font = assets.font(size)
    line_h = font.get_linesize() + line_gap
    lines = wrap_text_lines(s, font, r.w)
    if max_lines is not None:
        lines = lines[:max_lines]
    max_fit = max(0, r.h // line_h)
    lines = lines[:max_fit]
    y = r.y
    for line in lines:
        text(surface, assets, line, (r.x, y), size=size, color=color)
        y += line_h
    return y


def panel(surface: pygame.Surface, rect, color=PANEL, border=None) -> None:
    r = pygame.Rect(rect)
    pygame.draw.rect(surface, color, r, border_radius=6)
    if border:
        pygame.draw.rect(surface, border, r, width=2, border_radius=6)


def button(
    surface: pygame.Surface,
    assets: AssetStore,
    rect,
    label: str,
    mouse_pos: tuple[int, int],
    enabled: bool = True,
    size: int = 20,
) -> bool:
    """Draw a button; return True if the cursor is hovering it (and it's enabled)."""
    r = pygame.Rect(rect)
    hovered = enabled and r.collidepoint(mouse_pos)
    panel(surface, r, PANEL_HI if hovered else PANEL, border=ACCENT if hovered else DIM)
    text(
        surface,
        assets,
        label,
        r.center,
        size=size,
        color=WHITE if enabled else DIM,
        center=True,
    )
    return hovered


def bar(surface: pygame.Surface, rect, frac: float, color=GOOD, back=PANEL_HI) -> None:
    """A horizontal fill bar (patience/prep/freshness meters)."""
    r = pygame.Rect(rect)
    frac = max(0.0, min(1.0, frac))
    pygame.draw.rect(surface, back, r, border_radius=3)
    if frac > 0:
        fill = pygame.Rect(r.x, r.y, int(r.w * frac), r.h)
        pygame.draw.rect(surface, color, fill, border_radius=3)


def slider(surface: pygame.Surface, rect, frac: float, color=ACCENT) -> None:
    """A draggable-looking volume slider: filled track + a round handle at `frac`.
    Drawing only — callers turn mouse position into `frac` via slider_frac_for_x
    and hold the value themselves (settings live on AudioManager, not here)."""
    r = pygame.Rect(rect)
    bar(surface, r, frac, color=color, back=PANEL_HI)
    knob_x = r.x + int(r.w * max(0.0, min(1.0, frac)))
    pygame.draw.circle(surface, WHITE, (knob_x, r.centery), r.h // 2 + 5)
    pygame.draw.circle(surface, color, (knob_x, r.centery), r.h // 2 + 5, width=2)


def slider_frac_for_x(rect, x: int) -> float:
    """Pure: map a mouse x position to the 0..1 fraction along rect's width."""
    r = pygame.Rect(rect)
    if r.w == 0:
        return 0.0
    return max(0.0, min(1.0, (x - r.x) / r.w))


# --------------------------------------------------------------------------- #
# Charts & the traffic heat ramp (used by the traffic overlay + report)
# --------------------------------------------------------------------------- #
def lerp_color(c1, c2, t: float) -> tuple:
    """Blend two RGB tuples; t clamped to 0..1."""
    t = max(0.0, min(1.0, t))
    return tuple(int(round(a + (b - a) * t)) for a, b in zip(c1, c2))


# A sequential "foot traffic" ramp, quantized into crisp bands so it reads as
# pixel art rather than a smooth gradient. Magnitude is carried by lightness
# (PANEL_HI -> BAD -> ACCENT -> WHITE has monotonically rising luma), which keeps
# it legible without a green-vs-red judgement; green/red stay reserved for status.
_HEAT_STOPS = ((0.0, PANEL_HI), (0.45, BAD), (0.8, ACCENT), (1.0, WHITE))
_HEAT_BANDS = 6


def _ramp(t: float) -> tuple:
    t = max(0.0, min(1.0, t))
    for (t0, c0), (t1, c1) in zip(_HEAT_STOPS, _HEAT_STOPS[1:]):
        if t <= t1:
            span = t1 - t0 or 1.0
            return lerp_color(c0, c1, (t - t0) / span)
    return _HEAT_STOPS[-1][1]


_HEAT_STEPS = [_ramp(i / (_HEAT_BANDS - 1)) for i in range(_HEAT_BANDS)]


def heat_color(frac: float) -> tuple:
    """Map 0..1 intensity to one of _HEAT_BANDS discrete ramp colors."""
    frac = max(0.0, min(1.0, frac))
    return _HEAT_STEPS[min(_HEAT_BANDS - 1, int(frac * _HEAT_BANDS))]


def series_to_points(rect, series, vmax=None) -> list:
    """Pure: map a numeric series to polyline points inside rect (bottom = zero)."""
    r = pygame.Rect(rect)
    n = len(series)
    if n == 0:
        return []
    vmax = vmax if vmax is not None else (max(series) or 1.0)
    vmax = vmax or 1.0
    step = r.w / (n - 1) if n > 1 else 0
    pts = []
    for i, v in enumerate(series):
        frac = max(0.0, min(1.0, v / vmax))
        x = r.x + (i * step if n > 1 else r.w / 2)
        y = r.bottom - frac * r.h
        pts.append((int(round(x)), int(round(y))))
    return pts


def series_to_bar_rects(rect, series, vmax=None, gap: int = 1) -> list:
    """Pure: one pygame.Rect per value, baseline at rect.bottom, min 1px tall."""
    r = pygame.Rect(rect)
    n = len(series)
    if n == 0:
        return []
    vmax = vmax if vmax is not None else (max(series) or 1.0)
    vmax = vmax or 1.0
    slot = r.w / n
    bw = max(1, int(slot - gap))
    rects = []
    for i, v in enumerate(series):
        frac = max(0.0, min(1.0, v / vmax))
        h = max(1, int(round(frac * r.h)))
        x = int(r.x + i * slot)
        rects.append(pygame.Rect(x, r.bottom - h, bw, h))
    return rects


def sparkline(surface, rect, series, color=ACCENT, vmax=None, dot=True) -> None:
    """A tiny line chart with no axes; caller draws any surrounding panel."""
    pts = series_to_points(rect, series, vmax)
    if len(pts) >= 2:
        pygame.draw.lines(surface, color, False, pts, 2)
    if dot and pts:
        pygame.draw.circle(surface, color, pts[-1], 3)


def bar_chart(surface, rect, series, color=DIM, vmax=None,
              highlight: int | None = None, highlight_color=ACCENT) -> None:
    """A row of bars + a baseline hairline. `highlight` recolors one bar."""
    r = pygame.Rect(rect)
    rects = series_to_bar_rects(r, series, vmax)
    for i, br in enumerate(rects):
        pygame.draw.rect(surface, highlight_color if i == highlight else color, br)
    pygame.draw.line(surface, PANEL_HI, (r.x, r.bottom), (r.right, r.bottom), 1)


def heat_legend(surface, assets, rect, lo="quiet", hi="busy") -> None:
    """Chunky swatch strip of the heat bands, with end labels."""
    r = pygame.Rect(rect)
    n = len(_HEAT_STEPS)
    sw = r.w / n
    for i, c in enumerate(_HEAT_STEPS):
        pygame.draw.rect(surface, c, (int(r.x + i * sw), r.y, int(sw) + 1, r.h))
    text(surface, assets, lo, (r.x, r.bottom + 3), size=11, color=DIM)
    img = assets.font(11).render(hi, True, DIM)
    surface.blit(img, img.get_rect(topright=(r.right, r.bottom + 3)))


def wrap_text(assets, s: str, size: int, max_w: int) -> list:
    """Split a string into lines that fit `max_w` pixels at `size`."""
    font = assets.font(size)
    lines, cur = [], ""
    for word in s.split():
        trial = f"{cur} {word}".strip()
        if cur and font.size(trial)[0] > max_w:
            lines.append(cur)
            cur = word
        else:
            cur = trial
    if cur:
        lines.append(cur)
    return lines


def text_block(surface, assets, s: str, pos, size: int = 12, color=DIM,
               max_w: int = 200, line_h: int | None = None) -> int:
    """Draw wrapped text; returns the y just past the last line."""
    lh = line_h or size + 3
    x, y = pos
    for line in wrap_text(assets, s, size, max_w):
        text(surface, assets, line, (x, y), size=size, color=color)
        y += lh
    return y


# --------------------------------------------------------------------------- #
# Persistent stock dock (SupplyScene + ServiceScene share this so the player
# never has to open a menu to see what's in the truck)
# --------------------------------------------------------------------------- #
ICON_SIZE = 22
# Left-edge sliver that's clear of both scenes' walkable area in every scene
# that uses it: left of ServiceScene's truck interior, left of SupplyScene's
# negotiation box, and above both scenes' bottom HUD bar.
STOCK_DOCK = pygame.Rect(6, 8, 50, 524)


def stock_dock(surface: pygame.Surface, assets: AssetStore, rect, entries,
               title: str = "STOCK") -> None:
    """A persistent narrow panel listing every ingredient currently in stock as
    one icon + quantity row each. `entries` is `[(pre-scaled icon surface, qty)]`
    (callers cache the scaled icons themselves, per _coin_icon-style convention,
    since this redraws every frame). Rows that don't fit collapse into a "+N"
    footer rather than silently disappearing."""
    r = pygame.Rect(rect)
    panel(surface, r, PANEL, border=DIM)
    text(surface, assets, title, (r.centerx, r.y + 9), size=10, color=DIM, center=True)
    row_h = 30
    y = r.y + 20
    shown = 0
    for icon, qty in entries:
        if y + row_h > r.bottom - 12:
            break
        surface.blit(icon, icon.get_rect(center=(r.centerx, y + ICON_SIZE // 2)))
        color = BAD if qty <= 2 else WHITE
        text(surface, assets, str(qty), (r.centerx, y + ICON_SIZE + 6), size=12,
             color=color, center=True)
        y += row_h
        shown += 1
    if shown < len(entries):
        text(surface, assets, f"+{len(entries) - shown}", (r.centerx, r.bottom - 10),
             size=11, color=DIM, center=True)


def just_pressed(prev, cur, key: int) -> bool:
    """True on the frame `key` transitions from up to down."""
    return cur.is_down(key) and not prev.is_down(key)


def mouse_just_clicked(prev, cur, button_index: int = 0) -> bool:
    """True on the frame the given mouse button transitions from up to down."""
    return cur.mouse_pressed[button_index] and not prev.mouse_pressed[button_index]

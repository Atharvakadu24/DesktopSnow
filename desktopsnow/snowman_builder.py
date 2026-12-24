"""Interactive snowball scooping, rolling, stacking, and snowman building (DPI-aware global coords)."""

from __future__ import annotations

import math
import random
import time
from typing import TYPE_CHECKING, List, Optional, Tuple

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF, QRadialGradient

if TYPE_CHECKING:
    from .overlay_window import OverlayWindow
    from .window_tracker import Surface

MAX_LOOSE_BALLS = 24
MAX_SNOWMEN = 6
MIN_BALL_RADIUS = 7.5      # Logical px
MAX_BALL_RADIUS = 28.0     # Logical px
GRAVITY_LOGICAL = 650.0    # Logical px/s^2
MAX_THROW_SPEED = 1100.0   # Logical px/s
HARD_IMPACT_SPEED = 680.0  # Logical px/s
GRAB_PAD_LOGICAL = 10.0    # Logical px

_SCARF_PALETTE: Tuple[Tuple[QColor, QColor], ...] = (
    (QColor(214, 48, 56), QColor(162, 26, 34)),
    (QColor(42, 162, 82), QColor(24, 118, 54)),
    (QColor(48, 126, 218), QColor(28, 86, 164)),
    (QColor(230, 152, 36), QColor(182, 108, 18)),
)


class SnowBall:
    """A scoopable, rollable, stackable snowball (pos in physical px, radius in logical px)."""

    __slots__ = (
        "x",
        "y",
        "vx",
        "vy",
        "radius",
        "hwnd",
        "identity",
        "rel_x",
        "resting",
        "held",
        "stack_parent",
        "pop_t",
    )

    def __init__(self, x: float, y: float, radius: float = MIN_BALL_RADIUS) -> None:
        self.x = x
        self.y = y
        self.vx = 0.0
        self.vy = 0.0
        self.radius = radius  # Logical px
        self.hwnd: int = 0
        self.identity: Tuple[int, int, str] = (0, 0, "")
        self.rel_x: float = 0.0
        self.resting: bool = False
        self.held: bool = False
        self.stack_parent: Optional["SnowBall"] = None
        self.pop_t: float = 0.0


class BuiltSnowman:
    """A 3-ball stacked snowman (pos in physical px, radii in logical px)."""

    __slots__ = (
        "x",
        "y",
        "vx",
        "vy",
        "radii",
        "scarf_idx",
        "hwnd",
        "identity",
        "rel_x",
        "resting",
        "held",
        "pop_t",
        "anim_t",
    )

    def __init__(
        self,
        x: float,
        y: float,
        radii: Tuple[float, float, float],
        scarf_idx: int,
        hwnd: int,
        identity: Tuple[int, int, str],
        rel_x: float,
    ) -> None:
        self.x = x
        self.y = y  # Bottom contact y in physical pixels
        self.vx = 0.0
        self.vy = 0.0
        self.radii = radii  # Logical px (bottom, middle, top)
        self.scarf_idx = scarf_idx % len(_SCARF_PALETTE)
        self.hwnd = hwnd
        self.identity = identity
        self.rel_x = rel_x
        self.resting = True
        self.held = False
        self.pop_t = 0.0
        self.anim_t = 0.0

    @property
    def total_height(self) -> float:
        r0, r1, r2 = self.radii
        return (r0 * 1.85) + (r1 * 1.55) + (r2 * 1.75)

    def contains(self, px: float, py: float, dpr: float) -> bool:
        r0 = self.radii[0]
        half_w = max(r0 + GRAB_PAD_LOGICAL, 22.0) * dpr
        top_phys = self.y - (self.total_height + GRAB_PAD_LOGICAL) * dpr
        bot_phys = self.y + GRAB_PAD_LOGICAL * dpr
        return abs(px - self.x) <= half_w and top_phys <= py <= bot_phys


class SnowmanBuilder:
    """Shared multi-monitor snowball & snowman manager with per-monitor DPI scaling."""

    def __init__(self, seed: int | None = None) -> None:
        self.enabled: bool = True
        self._rng = random.Random(seed)
        self.balls: List[SnowBall] = []
        self.snowmen: List[BuiltSnowman] = []

        self._held_ball: Optional[SnowBall] = None
        self._held_snowman: Optional[BuiltSnowman] = None
        self._drag_offset: Tuple[float, float] = (0.0, 0.0)
        self._vel_vx: float = 0.0
        self._vel_vy: float = 0.0
        self._last_cursor: Tuple[float, float] = (0.0, 0.0)
        self._last_motion: float = 0.0

    @property
    def is_holding(self) -> bool:
        return self._held_ball is not None or self._held_snowman is not None

    @staticmethod
    def _overlay_for_phys_point(
        px: float, py: float, overlays: List["OverlayWindow"]
    ) -> Optional["OverlayWindow"]:
        for ov in overlays:
            pl, pt, pr, pb = ov._phys_rect
            if pl <= px < pr and pt <= py < pb:
                return ov
        return overlays[0] if overlays else None

    @staticmethod
    def _dpr_at(px: float, py: float, overlays: List["OverlayWindow"]) -> float:
        ov = SnowmanBuilder._overlay_for_phys_point(px, py, overlays)
        if ov is None:
            return 1.0
        return max(1.0, float(ov._screen.devicePixelRatio()))

    @staticmethod
    def _spawn_puff_phys(
        px: float, py: float, overlays: List["OverlayWindow"]
    ) -> None:
        ov = SnowmanBuilder._overlay_for_phys_point(px, py, overlays)
        if ov is None:
            return
        pl, pt, _pr, _pb = ov._phys_rect
        dpr = max(1.0, ov._screen.devicePixelRatio())
        ov._effects.spawn_puff((px - pl) / dpr, (py - pt) / dpr)

    def clear_all(self, overlays: Optional[List["OverlayWindow"]] = None) -> None:
        if overlays:
            for b in self.balls:
                for _ in range(4):
                    self._spawn_puff_phys(b.x, b.y, overlays)
            for sm in self.snowmen:
                dpr = self._dpr_at(sm.x, sm.y, overlays)
                for _ in range(10):
                    self._spawn_puff_phys(
                        sm.x + self._rng.uniform(-12.0, 12.0) * dpr,
                        sm.y - self._rng.uniform(4.0, sm.total_height) * dpr,
                        overlays,
                    )
        self.balls.clear()
        self.snowmen.clear()
        self._held_ball = None
        self._held_snowman = None

    def hit_test_interactive(
        self,
        px: float,
        py: float,
        ov: "OverlayWindow",
    ) -> bool:
        """Return True if physical cursor (px, py) is over a snowman, ball, or pile."""
        if not self.enabled:
            return False
        if self.is_holding:
            return True

        dpr = max(1.0, float(ov._screen.devicePixelRatio()))

        for sm in reversed(self.snowmen):
            if sm.contains(px, py, dpr):
                return True

        for b in reversed(self.balls):
            if math.hypot(px - b.x, py - b.y) <= (b.radius + GRAB_PAD_LOGICAL) * dpr:
                return True

        pl, pt, _pr, _pb = ov._phys_rect
        lx = (px - pl) / dpr
        ly = (py - pt) / dpr
        hm = ov._height_map

        for surf in hm._draw_surfaces:
            if lx < surf.left or lx > surf.right:
                continue
            pile = hm._piles.get(surf.hwnd)
            if pile is None or not pile.has_snow or not pile.is_x_visible(lx):
                continue
            h = pile.height_at(lx)
            if h >= 0.8:
                surf_y = surf.top_y - h
                if surf_y - 16.0 <= ly <= surf.top_y + 10.0:
                    return True
        return False

    def on_mouse_press(
        self,
        button: Qt.MouseButton,
        px: float,
        py: float,
        overlays: List["OverlayWindow"],
    ) -> bool:
        if not self.enabled:
            return False

        self._last_cursor = (px, py)
        self._last_motion = 0.0
        self._vel_vx = 0.0
        self._vel_vy = 0.0
        dpr = self._dpr_at(px, py, overlays)

        if button == Qt.MouseButton.RightButton:
            for idx in range(len(self.snowmen) - 1, -1, -1):
                sm = self.snowmen[idx]
                if sm.contains(px, py, dpr):
                    self.snowmen.pop(idx)
                    for _ in range(10):
                        self._spawn_puff_phys(
                            sm.x + self._rng.uniform(-12.0, 12.0) * dpr,
                            sm.y - self._rng.uniform(4.0, sm.total_height) * dpr,
                            overlays,
                        )
                    return True
            for idx in range(len(self.balls) - 1, -1, -1):
                b = self.balls[idx]
                if math.hypot(px - b.x, py - b.y) <= (b.radius + GRAB_PAD_LOGICAL) * dpr:
                    self._detach_children(b)
                    self.balls.pop(idx)
                    for _ in range(5):
                        self._spawn_puff_phys(b.x, b.y, overlays)
                    return True
            return False

        if button != Qt.MouseButton.LeftButton:
            return False

        # 1. Grab existing snowman
        for sm in reversed(self.snowmen):
            if sm.contains(px, py, dpr):
                sm.held = True
                sm.resting = False
                self._held_snowman = sm
                self._drag_offset = (sm.x - px, sm.y - py)
                return True

        # 2. Grab existing snowball
        for b in reversed(self.balls):
            if math.hypot(px - b.x, py - b.y) <= (b.radius + GRAB_PAD_LOGICAL) * dpr:
                self._detach_children(b)
                b.held = True
                b.resting = False
                b.stack_parent = None
                self._held_ball = b
                self._drag_offset = (b.x - px, b.y - py)
                return True

        # 3. Scoop a new snowball from the overlay under (px, py)
        ov = self._overlay_for_phys_point(px, py, overlays)
        if ov is None:
            return False
        pl, pt, _pr, _pb = ov._phys_rect
        dpr = max(1.0, float(ov._screen.devicePixelRatio()))
        lx = (px - pl) / dpr
        ly = (py - pt) / dpr
        hm = ov._height_map

        for surf in hm._draw_surfaces:
            if lx < surf.left or lx > surf.right:
                continue
            pile = hm._piles.get(surf.hwnd)
            if pile is None or not pile.has_snow or not pile.is_x_visible(lx):
                continue
            h = pile.height_at(lx)
            if h >= 0.8:
                surf_y = surf.top_y - h
                if surf_y - 16.0 <= ly <= surf.top_y + 10.0:
                    pile.melt_at(lx, 18.0, 28.0, 0.22)
                    if not pile.has_snow:
                        hm._refresh_draw_surfaces()
                    phys_surf_y = pt + surf_y * dpr
                    ball = SnowBall(px, min(py, phys_surf_y - 3.0 * dpr), MIN_BALL_RADIUS)
                    ball.held = True
                    self._add_ball(ball, overlays)
                    self._held_ball = ball
                    self._drag_offset = (0.0, 0.0)
                    ov._effects.spawn_puff(lx, surf_y)
                    return True

        return False

    def _add_ball(self, ball: SnowBall, overlays: List["OverlayWindow"]) -> None:
        while len(self.balls) >= MAX_LOOSE_BALLS:
            for idx, b in enumerate(self.balls):
                if not b.held:
                    self._detach_children(b)
                    self.balls.pop(idx)
                    self._spawn_puff_phys(b.x, b.y, overlays)
                    break
            else:
                break
        self.balls.append(ball)

    def _detach_children(self, parent: SnowBall) -> None:
        for b in self.balls:
            if b.stack_parent is parent:
                b.stack_parent = None
                b.resting = False

    def on_mouse_move(
        self,
        px: float,
        py: float,
        dt: float,
        overlays: List["OverlayWindow"],
    ) -> None:
        if not self.is_holding:
            return

        dx = px - self._last_cursor[0]
        dy = py - self._last_cursor[1]
        self._last_cursor = (px, py)
        self._last_motion = time.perf_counter()

        dpr = self._dpr_at(px, py, overlays)
        max_throw_phys = MAX_THROW_SPEED * dpr
        safe_dt = max(0.008, dt)
        inst_vx = max(-max_throw_phys, min(max_throw_phys, dx / safe_dt))
        inst_vy = max(-max_throw_phys, min(max_throw_phys, dy / safe_dt))
        self._vel_vx = self._vel_vx * 0.55 + inst_vx * 0.45
        self._vel_vy = self._vel_vy * 0.55 + inst_vy * 0.45

        if self._held_ball is not None:
            b = self._held_ball
            b.x = px + self._drag_offset[0]
            b.y = py + self._drag_offset[1]

            ov = self._overlay_for_phys_point(b.x, b.y, overlays)
            if ov is not None:
                pl, pt, _pr, _pb = ov._phys_rect
                ov_dpr = max(1.0, float(ov._screen.devicePixelRatio()))
                dx_log = abs(dx) / ov_dpr
                if dx_log > 0.8 and b.radius < MAX_BALL_RADIUS:
                    lx = (b.x - pl) / ov_dpr
                    ly = (b.y - pt) / ov_dpr
                    hm = ov._height_map
                    for surf in hm._draw_surfaces:
                        if lx < surf.left or lx > surf.right:
                            continue
                        pile = hm._piles.get(surf.hwnd)
                        if pile is None or not pile.has_snow or not pile.is_x_visible(lx):
                            continue
                        h = pile.height_at(lx)
                        if h > 0.3:
                            surf_y = surf.top_y - h
                            if abs(ly - surf_y) <= b.radius + 18.0:
                                melted, _, _ = pile.melt_at(
                                    lx, 14.0, 22.0, min(0.05, dx_log * 0.0025)
                                )
                                if melted > 0.0:
                                    b.radius = min(MAX_BALL_RADIUS, b.radius + melted * 0.14)
                                    if not pile.has_snow:
                                        hm._refresh_draw_surfaces()
                                break

        elif self._held_snowman is not None:
            sm = self._held_snowman
            sm.x = px + self._drag_offset[0]
            sm.y = py + self._drag_offset[1]

    def on_mouse_release(self, button: Qt.MouseButton) -> None:
        if button != Qt.MouseButton.LeftButton:
            return
        if time.perf_counter() - self._last_motion > 0.08:
            self._vel_vx = 0.0
            self._vel_vy = 0.0
        if self._held_ball is not None:
            b = self._held_ball
            b.held = False
            b.vx = self._vel_vx * 0.75
            b.vy = self._vel_vy * 0.75
            self._held_ball = None
        if self._held_snowman is not None:
            sm = self._held_snowman
            sm.held = False
            sm.vx = self._vel_vx * 0.5
            sm.vy = self._vel_vy * 0.5
            self._held_snowman = None

    def _find_surface_below(
        self,
        px: float,
        prev_py: float,
        new_py: float,
        overlays: List["OverlayWindow"],
    ) -> Optional[Tuple["OverlayWindow", "Surface", float, float]]:
        best: Optional[Tuple["OverlayWindow", "Surface", float, float]] = None
        for ov in overlays:
            pl, pt, pr, pb = ov._phys_rect
            if not (pl <= px < pr):
                continue
            dpr = max(1.0, float(ov._screen.devicePixelRatio()))
            lx = (px - pl) / dpr
            hm = ov._height_map
            for s in hm.surfaces:
                if lx < s.left or lx > s.right:
                    continue
                if not any(sl <= lx <= sr for sl, sr in s.visible_segments):
                    continue
                pile = hm._piles.get(s.hwnd)
                surf_y_phys = pt + (s.top_y - (pile.height_at(lx) if pile is not None else 0.0)) * dpr
                if prev_py - 8.0 * dpr <= surf_y_phys <= new_py + 8.0 * dpr:
                    if best is None or surf_y_phys < best[2]:
                        best = (ov, s, surf_y_phys, dpr)
        return best

    def _try_stack_on_ball(
        self, b: SnowBall, dpr: float, overlays: List["OverlayWindow"]
    ) -> bool:
        b_r_phys = b.radius * dpr
        for other in self.balls:
            if other is b or other.held or not other.resting:
                continue
            if any(c.stack_parent is other for c in self.balls):
                continue

            depth = 1
            cur = other
            while cur.stack_parent is not None:
                cur = cur.stack_parent
                depth += 1
                if depth >= 3:
                    break
            if depth >= 3:
                continue

            o_r_phys = other.radius * dpr
            if abs(b.x - other.x) <= max(12.0 * dpr, o_r_phys * 0.85):
                target_y = other.y - o_r_phys - b_r_phys * 0.82
                if (
                    b.y < other.y
                    and b.y + b_r_phys >= other.y - o_r_phys - 16.0 * dpr
                    and b.vy >= -45.0 * dpr
                ):
                    b.x = other.x
                    b.y = target_y
                    b.vx = 0.0
                    b.vy = 0.0
                    b.resting = True
                    b.stack_parent = other
                    b.hwnd = other.hwnd
                    b.identity = other.identity
                    b.rel_x = other.rel_x
                    self._spawn_puff_phys(b.x, b.y + b_r_phys, overlays)
                    self._check_snowman_formation(b, dpr, overlays)
                    return True
        return False

    def _check_snowman_formation(
        self, top_ball: SnowBall, dpr: float, overlays: List["OverlayWindow"]
    ) -> None:
        mid_ball = top_ball.stack_parent
        if mid_ball is None:
            return
        bot_ball = mid_ball.stack_parent
        if bot_ball is None:
            return
        if bot_ball.radius < mid_ball.radius * 0.85:
            return

        r_sorted = sorted([bot_ball.radius, mid_ball.radius, top_ball.radius], reverse=True)
        radii = (
            max(10.0, r_sorted[0]),
            max(8.0, min(r_sorted[0] * 0.86, r_sorted[1])),
            max(6.5, min(r_sorted[1] * 0.85, r_sorted[2])),
        )
        base_y = bot_ball.y + bot_ball.radius * dpr
        sm = BuiltSnowman(
            x=bot_ball.x,
            y=base_y,
            radii=radii,
            scarf_idx=self._rng.randrange(len(_SCARF_PALETTE)),
            hwnd=bot_ball.hwnd,
            identity=bot_ball.identity,
            rel_x=bot_ball.rel_x,
        )
        for b in (bot_ball, mid_ball, top_ball):
            if b in self.balls:
                self.balls.remove(b)
        while len(self.snowmen) >= MAX_SNOWMEN:
            self.snowmen.pop(0)
        self.snowmen.append(sm)
        for _ in range(12):
            self._spawn_puff_phys(
                sm.x + self._rng.uniform(-12.0, 12.0) * dpr,
                sm.y - self._rng.uniform(4.0, sm.total_height) * dpr,
                overlays,
            )

    def update(self, dt: float, overlays: List["OverlayWindow"]) -> None:
        if not self.enabled or dt <= 0.0 or not overlays:
            return

        min_vx = min(ov._phys_rect[0] for ov in overlays)
        max_vx = max(ov._phys_rect[2] for ov in overlays)
        max_vy = max(ov._phys_rect[3] for ov in overlays)

        surf_lookup = {}
        for ov in overlays:
            pl, pt, _pr, _pb = ov._phys_rect
            dpr = max(1.0, float(ov._screen.devicePixelRatio()))
            for s in ov._height_map.surfaces:
                surf_lookup.setdefault(s.hwnd, []).append((ov, s, pl, pt, dpr))

        alive_balls: List[SnowBall] = []
        for b in list(self.balls):
            if b not in self.balls:
                continue
            if b.held:
                alive_balls.append(b)
                continue

            dpr = self._dpr_at(b.x, b.y, overlays)
            b_r_phys = b.radius * dpr

            if b.resting:
                if b.stack_parent is not None:
                    p = b.stack_parent
                    if p not in self.balls or p.held or not p.resting:
                        b.stack_parent = None
                        b.resting = False
                    else:
                        b.x = p.x
                        b.y = p.y - (p.radius + b.radius * 0.82) * dpr
                        b.hwnd = p.hwnd
                        b.identity = p.identity
                        b.rel_x = p.rel_x
                        alive_balls.append(b)
                        continue
                else:
                    entries = surf_lookup.get(b.hwnd)
                    attached = False
                    if entries:
                        for ov, s, pl, pt, ov_dpr in entries:
                            if s.identity != b.identity:
                                continue
                            new_px = pl + (s.left + b.rel_x) * ov_dpr
                            lx = (new_px - pl) / ov_dpr
                            if any(sl <= lx <= sr for sl, sr in s.visible_segments):
                                pile = ov._height_map._piles.get(s.hwnd)
                                surf_y_phys = pt + (s.top_y - (pile.height_at(lx) if pile is not None else 0.0)) * ov_dpr
                                b.x = new_px
                                b.y = surf_y_phys - b.radius * 0.85 * ov_dpr
                                attached = True
                                break
                    if attached:
                        alive_balls.append(b)
                        continue
                    b.resting = False

            prev_bot = b.y + b_r_phys
            b.vy += (GRAVITY_LOGICAL * dpr) * dt
            b.x += b.vx * dt
            b.y += b.vy * dt
            b.vx *= max(0.0, 1.0 - 0.6 * dt)

            if b.y - b_r_phys > max_vy + 60.0 * dpr or b.x < min_vx - 100.0 * dpr or b.x > max_vx + 100.0 * dpr:
                continue

            if self._try_stack_on_ball(b, dpr, overlays):
                if b in self.balls:
                    alive_balls.append(b)
                continue

            new_bot = b.y + b_r_phys
            prev_check = min(prev_bot, b.y - b_r_phys) if b.vy < 170.0 * dpr else prev_bot
            hit = self._find_surface_below(b.x, prev_check, new_bot, overlays)
            if hit is not None and b.vy >= 0.0:
                ov, s, surf_y_phys, ov_dpr = hit
                if b.vy > HARD_IMPACT_SPEED * ov_dpr:
                    for _ in range(8):
                        self._spawn_puff_phys(
                            b.x + self._rng.uniform(-8.0, 8.0) * ov_dpr,
                            surf_y_phys - self._rng.uniform(0.0, 8.0) * ov_dpr,
                            overlays,
                        )
                    continue
                pl = ov._phys_rect[0]
                b.y = surf_y_phys - b.radius * 0.85 * ov_dpr
                b.vy = 0.0
                b.vx = 0.0
                b.resting = True
                b.hwnd = s.hwnd
                b.identity = s.identity
                b.rel_x = (b.x - pl) / ov_dpr - s.left
                self._spawn_puff_phys(b.x, surf_y_phys, overlays)

            alive_balls.append(b)

        self.balls = [b for b in alive_balls if b in self.balls]

        alive_men: List[BuiltSnowman] = []
        for sm in self.snowmen:
            sm.anim_t += dt
            if sm.pop_t < 1.0:
                sm.pop_t = min(1.0, sm.pop_t + dt * 3.5)

            if sm.held:
                alive_men.append(sm)
                continue

            dpr = self._dpr_at(sm.x, sm.y, overlays)

            if sm.resting:
                entries = surf_lookup.get(sm.hwnd)
                attached = False
                if entries:
                    for ov, s, pl, pt, ov_dpr in entries:
                        if s.identity != sm.identity:
                            continue
                        new_px = pl + (s.left + sm.rel_x) * ov_dpr
                        lx = (new_px - pl) / ov_dpr
                        if any(sl <= lx <= sr for sl, sr in s.visible_segments):
                            pile = ov._height_map._piles.get(s.hwnd)
                            surf_y_phys = pt + (s.top_y - (pile.height_at(lx) if pile is not None else 0.0)) * ov_dpr
                            sm.x = new_px
                            sm.y = surf_y_phys
                            attached = True
                            break
                if attached:
                    alive_men.append(sm)
                    continue
                sm.resting = False

            prev_y = sm.y
            sm.vy += (GRAVITY_LOGICAL * dpr) * dt
            sm.x += sm.vx * dt
            sm.y += sm.vy * dt
            sm.vx *= max(0.0, 1.0 - 1.2 * dt)

            if sm.y > max_vy + 80.0 * dpr or sm.x < min_vx - 100.0 * dpr or sm.x > max_vx + 100.0 * dpr:
                continue

            hit = self._find_surface_below(sm.x, prev_y, sm.y, overlays)
            if hit is not None and sm.vy >= 0.0:
                ov, s, surf_y_phys, ov_dpr = hit
                pl = ov._phys_rect[0]
                sm.y = surf_y_phys
                sm.vy = 0.0
                sm.vx = 0.0
                sm.resting = True
                sm.hwnd = s.hwnd
                sm.identity = s.identity
                sm.rel_x = (sm.x - pl) / ov_dpr - s.left
                self._spawn_puff_phys(sm.x - 6.0 * ov_dpr, surf_y_phys, overlays)
                self._spawn_puff_phys(sm.x + 6.0 * ov_dpr, surf_y_phys, overlays)

            alive_men.append(sm)
        self.snowmen = alive_men

    def draw_for_overlay(self, painter: QPainter, ov: "OverlayWindow") -> None:
        if not self.enabled or (not self.balls and not self.snowmen):
            return

        pl, pt, pr, pb = ov._phys_rect
        dpr = max(1.0, float(ov._screen.devicePixelRatio()))
        inv_dpr = 1.0 / dpr

        # Draw directly in ov's local logical coords so logical sizes match 100%/125%/150% DPI
        for b in self.balls:
            r = b.radius
            lx = (b.x - pl) * inv_dpr
            ly = (b.y - pt) * inv_dpr
            r_phys = r * dpr
            if b.x + r_phys < pl - 20.0 or b.x - r_phys > pr + 20.0 or b.y + r_phys < pt - 20.0 or b.y - r_phys > pb + 20.0:
                continue
            grad = QRadialGradient(lx - r * 0.28, ly - r * 0.28, r * 1.35)
            grad.setColorAt(0.0, QColor(255, 255, 255))
            grad.setColorAt(0.65, QColor(238, 245, 254))
            grad.setColorAt(1.0, QColor(202, 218, 240))
            painter.setPen(QPen(QColor(175, 198, 224, 150), 0.9))
            painter.setBrush(grad)
            painter.drawEllipse(QPointF(lx, ly), r, r * 0.94)

        for sm in self.snowmen:
            if sm.x < pl - 60.0 * dpr or sm.x > pr + 60.0 * dpr or sm.y < pt - 20.0 * dpr or sm.y - sm.total_height * dpr > pb + 20.0 * dpr:
                continue
            lx = (sm.x - pl) * inv_dpr
            ly = (sm.y - pt) * inv_dpr
            self._draw_snowman(painter, sm, lx, ly)

    def _draw_snowman(self, painter: QPainter, sm: BuiltSnowman, lx: float, ly: float) -> None:
        r0, r1, r2 = sm.radii
        t = sm.pop_t
        pop = (1.0 + 0.16 * math.sin(t * math.pi)) if t < 1.0 else 1.0

        painter.save()
        painter.translate(lx, ly)
        painter.scale(pop, pop)

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(40, 68, 108, 80))
        painter.drawEllipse(QPointF(0.0, 0.0), r0 * 1.05, 3.8)

        c0_y = -r0 * 0.9
        c1_y = c0_y - r0 * 0.8 - r1 * 0.72
        c2_y = c1_y - r1 * 0.75 - r2 * 0.72

        for cy, r in ((c0_y, r0), (c1_y, r1), (c2_y, r2)):
            grad = QRadialGradient(-r * 0.28, cy - r * 0.28, r * 1.4)
            grad.setColorAt(0.0, QColor(255, 255, 255))
            grad.setColorAt(0.65, QColor(240, 247, 255))
            grad.setColorAt(1.0, QColor(205, 222, 242))
            painter.setPen(QPen(QColor(175, 198, 224, 145), 0.9))
            painter.setBrush(grad)
            painter.drawEllipse(QPointF(0.0, cy), r, r * 0.94)

        arm_pen = QPen(QColor(108, 68, 34), 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        painter.setPen(arm_pen)
        painter.drawLine(QPointF(-r1 * 0.8, c1_y), QPointF(-r1 * 1.85, c1_y - r1 * 0.45))
        painter.drawLine(QPointF(r1 * 0.8, c1_y), QPointF(r1 * 1.85, c1_y - r1 * 0.45))

        sc_main, sc_dark = _SCARF_PALETTE[sm.scarf_idx]
        neck_y = (c1_y - r1 * 0.65 + c2_y + r2 * 0.65) * 0.5
        painter.setPen(QPen(sc_dark, 0.8))
        painter.setBrush(sc_main)
        painter.drawRoundedRect(QRectF(-r2 * 0.95, neck_y - 2.0, r2 * 1.9, 4.2), 1.8, 1.8)
        sway = math.sin(sm.anim_t * 3.0) * 1.6
        tail = QPolygonF(
            [
                QPointF(r2 * 0.45, neck_y),
                QPointF(r2 * 1.15 + sway, neck_y + 5.5),
                QPointF(r2 * 0.85 + sway, neck_y + 9.0),
                QPointF(r2 * 0.35, neck_y + 3.5),
            ]
        )
        painter.drawPolygon(tail)

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(28, 32, 40))
        painter.drawEllipse(QPointF(-r2 * 0.34, c2_y - r2 * 0.18), 1.5, 1.5)
        painter.drawEllipse(QPointF(r2 * 0.34, c2_y - r2 * 0.18), 1.5, 1.5)

        painter.setBrush(QColor(242, 122, 28))
        nose = QPolygonF(
            [
                QPointF(0.0, c2_y - 0.5),
                QPointF(r2 * 0.72, c2_y + 1.2),
                QPointF(0.0, c2_y + 2.4),
            ]
        )
        painter.drawPolygon(nose)

        painter.restore()

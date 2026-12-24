"""Interactive snowball scooping, rolling, stacking, and snowman building."""

from __future__ import annotations

import math
import random
from typing import List, Optional, Tuple

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPolygonF, QRadialGradient

from .effects import EffectSystem
from .height_map import HeightMapManager
from .window_tracker import Surface

MAX_LOOSE_BALLS = 24
MAX_SNOWMEN = 6
MIN_BALL_RADIUS = 6.5
MAX_BALL_RADIUS = 24.0
HARD_IMPACT_SPEED = 580.0

_SCARF_PALETTE: Tuple[Tuple[QColor, QColor], ...] = (
    (QColor(214, 48, 56), QColor(162, 26, 34)),
    (QColor(42, 162, 82), QColor(24, 118, 54)),
    (QColor(48, 126, 218), QColor(28, 86, 164)),
    (QColor(230, 152, 36), QColor(182, 108, 18)),
)


class SnowBall:
    """A scoopable, rollable, stackable snowball."""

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
        self.radius = radius
        self.hwnd: int = 0
        self.identity: Tuple[int, int, str] = (0, 0, "")
        self.rel_x: float = 0.0
        self.resting: bool = False
        self.held: bool = False
        self.stack_parent: Optional["SnowBall"] = None
        self.pop_t: float = 0.0


class BuiltSnowman:
    """A 3-ball stacked snowman built by the user."""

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
        self.y = y  # Bottom contact y
        self.vx = 0.0
        self.vy = 0.0
        self.radii = radii  # (bottom, middle, top)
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

    def contains(self, px: float, py: float) -> bool:
        r0 = self.radii[0]
        half_w = max(r0 + 8.0, 18.0)
        return (
            abs(px - self.x) <= half_w
            and (self.y - self.total_height - 8.0) <= py <= (self.y + 8.0)
        )


class SnowmanBuilder:
    """Manages mouse scooping, rolling, throwing, stacking, and snowman rendering."""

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

    @property
    def is_holding(self) -> bool:
        return self._held_ball is not None or self._held_snowman is not None

    def clear_all(self, effects: Optional[EffectSystem] = None) -> None:
        if effects is not None:
            for b in self.balls:
                for _ in range(4):
                    effects.spawn_puff(b.x, b.y)
            for sm in self.snowmen:
                for _ in range(10):
                    effects.spawn_puff(
                        sm.x + self._rng.uniform(-10.0, 10.0),
                        sm.y - self._rng.uniform(4.0, sm.total_height),
                    )
        self.balls.clear()
        self.snowmen.clear()
        self._held_ball = None
        self._held_snowman = None

    def hit_test_interactive(
        self,
        cx: float,
        cy: float,
        height_map: HeightMapManager,
    ) -> bool:
        """Return True if cursor is over a snowman, snowball, or scoopable snow pile."""
        if not self.enabled:
            return False
        if self.is_holding:
            return True

        for sm in reversed(self.snowmen):
            if sm.contains(cx, cy):
                return True

        for b in reversed(self.balls):
            if math.hypot(cx - b.x, cy - b.y) <= b.radius + 8.0:
                return True

        for surf in height_map._draw_surfaces:
            if cx < surf.left or cx > surf.right:
                continue
            pile = height_map._piles.get(surf.hwnd)
            if pile is None or not pile.has_snow or not pile.is_x_visible(cx):
                continue
            h = pile.height_at(cx)
            if h >= 0.8:
                surf_y = surf.top_y - h
                if surf_y - 16.0 <= cy <= surf.top_y + 10.0:
                    return True
        return False

    def on_mouse_press(
        self,
        button: Qt.MouseButton,
        cx: float,
        cy: float,
        height_map: HeightMapManager,
        effects: EffectSystem,
    ) -> bool:
        if not self.enabled:
            return False

        self._last_cursor = (cx, cy)
        self._vel_vx = 0.0
        self._vel_vy = 0.0

        if button == Qt.MouseButton.RightButton:
            # Right-click removes a snowman or snowball
            for idx in range(len(self.snowmen) - 1, -1, -1):
                sm = self.snowmen[idx]
                if sm.contains(cx, cy):
                    self.snowmen.pop(idx)
                    for _ in range(10):
                        effects.spawn_puff(
                            sm.x + self._rng.uniform(-10.0, 10.0),
                            sm.y - self._rng.uniform(4.0, sm.total_height),
                        )
                    return True
            for idx in range(len(self.balls) - 1, -1, -1):
                b = self.balls[idx]
                if math.hypot(cx - b.x, cy - b.y) <= b.radius + 8.0:
                    self._detach_children(b)
                    self.balls.pop(idx)
                    for _ in range(5):
                        effects.spawn_puff(b.x, b.y)
                    return True
            return False

        if button != Qt.MouseButton.LeftButton:
            return False

        # 1. Grab existing snowman
        for sm in reversed(self.snowmen):
            if sm.contains(cx, cy):
                sm.held = True
                sm.resting = False
                self._held_snowman = sm
                self._drag_offset = (sm.x - cx, sm.y - cy)
                return True

        # 2. Grab existing snowball
        for b in reversed(self.balls):
            if math.hypot(cx - b.x, cy - b.y) <= b.radius + 8.0:
                self._detach_children(b)
                b.held = True
                b.resting = False
                b.stack_parent = None
                self._held_ball = b
                self._drag_offset = (b.x - cx, b.y - cy)
                return True

        # 3. Scoop a new snowball from a snow pile
        for surf in height_map._draw_surfaces:
            if cx < surf.left or cx > surf.right:
                continue
            pile = height_map._piles.get(surf.hwnd)
            if pile is None or not pile.has_snow or not pile.is_x_visible(cx):
                continue
            h = pile.height_at(cx)
            if h >= 0.8:
                surf_y = surf.top_y - h
                if surf_y - 16.0 <= cy <= surf.top_y + 10.0:
                    pile.melt_at(cx, 18.0, 28.0, 0.22)
                    if not pile.has_snow:
                        height_map._refresh_draw_surfaces()
                    ball = SnowBall(cx, min(cy, surf_y - 3.0), MIN_BALL_RADIUS)
                    ball.held = True
                    self._add_ball(ball, effects)
                    self._held_ball = ball
                    self._drag_offset = (0.0, 0.0)
                    effects.spawn_puff(cx, surf_y)
                    return True

        return False

    def _add_ball(self, ball: SnowBall, effects: EffectSystem) -> None:
        while len(self.balls) >= MAX_LOOSE_BALLS:
            # Remove oldest non-held ball
            for idx, b in enumerate(self.balls):
                if not b.held:
                    self._detach_children(b)
                    self.balls.pop(idx)
                    effects.spawn_puff(b.x, b.y)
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
        cx: float,
        cy: float,
        dt: float,
        height_map: HeightMapManager,
    ) -> None:
        if not self.is_holding:
            return

        dx = cx - self._last_cursor[0]
        dy = cy - self._last_cursor[1]
        self._last_cursor = (cx, cy)

        safe_dt = max(0.008, dt)
        inst_vx = max(-900.0, min(900.0, dx / safe_dt))
        inst_vy = max(-900.0, min(900.0, dy / safe_dt))
        self._vel_vx = self._vel_vx * 0.55 + inst_vx * 0.45
        self._vel_vy = self._vel_vy * 0.55 + inst_vy * 0.45

        if self._held_ball is not None:
            b = self._held_ball
            b.x = cx + self._drag_offset[0]
            b.y = cy + self._drag_offset[1]

            # Roll along a snow pile to grow bigger!
            if abs(dx) > 0.6 and b.radius < MAX_BALL_RADIUS:
                for surf in height_map._draw_surfaces:
                    if b.x < surf.left or b.x > surf.right:
                        continue
                    pile = height_map._piles.get(surf.hwnd)
                    if pile is None or not pile.has_snow or not pile.is_x_visible(b.x):
                        continue
                    h = pile.height_at(b.x)
                    if h > 0.3:
                        surf_y = surf.top_y - h
                        if abs(b.y - surf_y) <= b.radius + 18.0:
                            melted, _, _ = pile.melt_at(b.x, 14.0, 22.0, min(0.05, abs(dx) * 0.003))
                            if melted > 0.0:
                                b.radius = min(MAX_BALL_RADIUS, b.radius + melted * 0.14)
                                if not pile.has_snow:
                                    height_map._refresh_draw_surfaces()
                            break

        elif self._held_snowman is not None:
            sm = self._held_snowman
            sm.x = cx + self._drag_offset[0]
            sm.y = cy + self._drag_offset[1]

    def on_mouse_release(self, button: Qt.MouseButton) -> None:
        if button != Qt.MouseButton.LeftButton:
            return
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
        x: float,
        prev_y: float,
        new_y: float,
        surfaces: List[Surface],
        height_map: HeightMapManager,
    ) -> Optional[Tuple[Surface, float]]:
        best: Optional[Tuple[Surface, float]] = None
        for s in surfaces:
            if x < s.left or x > s.right:
                continue
            visible = any(sl <= x <= sr for sl, sr in s.visible_segments)
            if not visible:
                continue
            pile = height_map._piles.get(s.hwnd)
            surf_y = s.top_y - (pile.height_at(x) if pile is not None else 0.0)
            if prev_y - 6.0 <= surf_y <= new_y + 6.0:
                if best is None or surf_y < best[1]:
                    best = (s, surf_y)
        return best

    def _try_stack_on_ball(self, b: SnowBall, effects: EffectSystem) -> bool:
        for other in self.balls:
            if other is b or other.held or not other.resting:
                continue
            # Ensure we don't exceed 3-ball stack
            depth = 1
            cur = other
            while cur.stack_parent is not None:
                cur = cur.stack_parent
                depth += 1
                if depth >= 3:
                    break
            if depth >= 3:
                continue

            if abs(b.x - other.x) <= max(10.0, other.radius * 0.85):
                target_y = other.y - other.radius - b.radius * 0.82
                if abs((b.y + b.radius) - (other.y - other.radius)) <= 14.0 and b.vy >= -40.0:
                    b.x = other.x
                    b.y = target_y
                    b.vx = 0.0
                    b.vy = 0.0
                    b.resting = True
                    b.stack_parent = other
                    b.hwnd = other.hwnd
                    b.identity = other.identity
                    b.rel_x = other.rel_x
                    effects.spawn_puff(b.x, b.y + b.radius)
                    self._check_snowman_formation(b, effects)
                    return True
        return False

    def _check_snowman_formation(self, top_ball: SnowBall, effects: EffectSystem) -> None:
        mid_ball = top_ball.stack_parent
        if mid_ball is None:
            return
        bot_ball = mid_ball.stack_parent
        if bot_ball is None:
            return

        # Sort radii largest-at-bottom so any 3-ball stack with largest base (or close) forms a cute snowman
        r_sorted = sorted([bot_ball.radius, mid_ball.radius, top_ball.radius], reverse=True)
        if bot_ball.radius < mid_ball.radius * 0.85:
            return

        radii = (
            max(10.0, r_sorted[0]),
            max(8.0, min(r_sorted[0] * 0.86, r_sorted[1])),
            max(6.5, min(r_sorted[1] * 0.85, r_sorted[2])),
        )
        base_y = bot_ball.y + bot_ball.radius
        sm = BuiltSnowman(
            x=bot_ball.x,
            y=base_y,
            radii=radii,
            scarf_idx=self._rng.randrange(len(_SCARF_PALETTE)),
            hwnd=bot_ball.hwnd,
            identity=bot_ball.identity,
            rel_x=bot_ball.rel_x,
        )
        # Remove the 3 balls and add the snowman
        for b in (bot_ball, mid_ball, top_ball):
            if b in self.balls:
                self.balls.remove(b)
        while len(self.snowmen) >= MAX_SNOWMEN:
            self.snowmen.pop(0)
        self.snowmen.append(sm)
        for _ in range(12):
            effects.spawn_puff(
                sm.x + self._rng.uniform(-12.0, 12.0),
                sm.y - self._rng.uniform(4.0, sm.total_height),
            )

    def update(
        self,
        dt: float,
        surfaces: List[Surface],
        height_map: HeightMapManager,
        effects: EffectSystem,
        screen_w: float,
        screen_h: float,
    ) -> None:
        if not self.enabled or dt <= 0.0:
            return

        surf_map = {s.hwnd: s for s in surfaces}

        # Update snowballs
        alive_balls: List[SnowBall] = []
        for b in self.balls:
            if b.held:
                alive_balls.append(b)
                continue

            if b.resting:
                if b.stack_parent is not None:
                    p = b.stack_parent
                    if p not in self.balls or p.held or not p.resting:
                        b.stack_parent = None
                        b.resting = False
                    else:
                        b.x = p.x
                        b.y = p.y - p.radius - b.radius * 0.82
                        b.hwnd = p.hwnd
                        b.identity = p.identity
                        b.rel_x = p.rel_x
                        alive_balls.append(b)
                        continue
                else:
                    s = surf_map.get(b.hwnd)
                    if s is None or s.identity != b.identity:
                        b.resting = False
                    else:
                        new_x = s.left + b.rel_x
                        visible = any(sl <= new_x <= sr for sl, sr in s.visible_segments)
                        if not visible:
                            b.resting = False
                        else:
                            b.x = new_x
                            pile = height_map._piles.get(s.hwnd)
                            surf_y = s.top_y - (pile.height_at(b.x) if pile is not None else 0.0)
                            b.y = surf_y - b.radius * 0.85
                            alive_balls.append(b)
                            continue

            # Falling / thrown snowball
            prev_bot = b.y + b.radius
            b.vy += 540.0 * dt
            b.x += b.vx * dt
            b.y += b.vy * dt
            b.vx *= max(0.0, 1.0 - 0.6 * dt)

            if b.y - b.radius > screen_h + 40.0 or b.x < -80.0 or b.x > screen_w + 80.0:
                continue

            if self._try_stack_on_ball(b, effects):
                # _check_snowman_formation may have merged it
                if b in self.balls:
                    alive_balls.append(b)
                continue

            new_bot = b.y + b.radius
            prev_check = min(prev_bot, b.y - b.radius) if b.vy < 140.0 else prev_bot
            hit = self._find_surface_below(
                b.x, prev_check, new_bot, surfaces, height_map
            )
            if hit is not None and b.vy >= 0.0:
                s, surf_y = hit
                if b.vy > HARD_IMPACT_SPEED:
                    for _ in range(8):
                        effects.spawn_puff(
                            b.x + self._rng.uniform(-6.0, 6.0),
                            surf_y - self._rng.uniform(0.0, 6.0),
                        )
                    continue
                b.y = surf_y - b.radius * 0.85
                b.vy = 0.0
                b.vx = 0.0
                b.resting = True
                b.hwnd = s.hwnd
                b.identity = s.identity
                b.rel_x = b.x - s.left
                effects.spawn_puff(b.x, surf_y)

            alive_balls.append(b)

        # Keep any newly formed or still-valid balls (avoid duplicating merged ones)
        self.balls = [b for b in alive_balls if b in self.balls]

        # Update built snowmen
        alive_men: List[BuiltSnowman] = []
        for sm in self.snowmen:
            sm.anim_t += dt
            if sm.pop_t < 1.0:
                sm.pop_t = min(1.0, sm.pop_t + dt * 3.5)

            if sm.held:
                alive_men.append(sm)
                continue

            if sm.resting:
                s = surf_map.get(sm.hwnd)
                if s is None or s.identity != sm.identity:
                    sm.resting = False
                else:
                    new_x = s.left + sm.rel_x
                    visible = any(sl <= new_x <= sr for sl, sr in s.visible_segments)
                    if not visible:
                        sm.resting = False
                    else:
                        sm.x = new_x
                        pile = height_map._piles.get(s.hwnd)
                        sm.y = s.top_y - (pile.height_at(sm.x) if pile is not None else 0.0)
                        alive_men.append(sm)
                        continue

            prev_y = sm.y
            sm.vy += 540.0 * dt
            sm.x += sm.vx * dt
            sm.y += sm.vy * dt
            sm.vx *= max(0.0, 1.0 - 1.2 * dt)

            if sm.y > screen_h + 60.0 or sm.x < -80.0 or sm.x > screen_w + 80.0:
                continue

            hit = self._find_surface_below(sm.x, prev_y, sm.y, surfaces, height_map)
            if hit is not None and sm.vy >= 0.0:
                s, surf_y = hit
                sm.y = surf_y
                sm.vy = 0.0
                sm.vx = 0.0
                sm.resting = True
                sm.hwnd = s.hwnd
                sm.identity = s.identity
                sm.rel_x = sm.x - s.left
                effects.spawn_puff(sm.x - 5.0, surf_y)
                effects.spawn_puff(sm.x + 5.0, surf_y)

            alive_men.append(sm)
        self.snowmen = alive_men

    def draw(self, painter: QPainter) -> None:
        if not self.enabled:
            return

        # Draw loose & stacked snowballs
        for b in self.balls:
            r = b.radius
            grad = QRadialGradient(b.x - r * 0.28, b.y - r * 0.28, r * 1.35)
            grad.setColorAt(0.0, QColor(255, 255, 255))
            grad.setColorAt(0.65, QColor(238, 245, 254))
            grad.setColorAt(1.0, QColor(202, 218, 240))
            painter.setPen(QPen(QColor(175, 198, 224, 150), 0.9))
            painter.setBrush(grad)
            painter.drawEllipse(QPointF(b.x, b.y), r, r * 0.94)

        # Draw built snowmen
        for sm in self.snowmen:
            self._draw_snowman(painter, sm)

    def _draw_snowman(self, painter: QPainter, sm: BuiltSnowman) -> None:
        r0, r1, r2 = sm.radii
        # Pop animation curve (overshoots slightly then settles)
        t = sm.pop_t
        if t < 1.0:
            pop = 1.0 + 0.16 * math.sin(t * math.pi)
        else:
            pop = 1.0

        painter.save()
        painter.translate(sm.x, sm.y)
        painter.scale(pop, pop)

        # Contact shadow
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(40, 68, 108, 80))
        painter.drawEllipse(QPointF(0.0, 0.0), r0 * 1.05, 3.8)

        # Three stacked snowballs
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

        # Stick arms on middle ball
        arm_pen = QPen(QColor(108, 68, 34), 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        painter.setPen(arm_pen)
        painter.drawLine(QPointF(-r1 * 0.8, c1_y), QPointF(-r1 * 1.85, c1_y - r1 * 0.45))
        painter.drawLine(QPointF(r1 * 0.8, c1_y), QPointF(r1 * 1.85, c1_y - r1 * 0.45))

        # Festive scarf around neck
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

        # Coal eyes
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(28, 32, 40))
        painter.drawEllipse(QPointF(-r2 * 0.34, c2_y - r2 * 0.18), 1.5, 1.5)
        painter.drawEllipse(QPointF(r2 * 0.34, c2_y - r2 * 0.18), 1.5, 1.5)

        # Carrot nose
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

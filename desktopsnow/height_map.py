"""Per-window snow height maps, Gaussian clumping, relaxation, tapering, and mound rendering."""

from __future__ import annotations

import math
import random
from typing import TYPE_CHECKING, Dict, List, Set, Tuple

import numpy as np
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen

from .window_tracker import Surface

if TYPE_CHECKING:
    from .effects import EffectSystem

# ---------------------------------------------------------------------------
# Tunable piling & melt constants
# ---------------------------------------------------------------------------
MELT_ENABLED = True
MELT_RADIUS = 35.0
MELT_TRIGGER_DISTANCE = 40.0
MELT_TRIGGER_DIST = MELT_TRIGGER_DISTANCE
MELT_RATE = 24.0  # px/s at cursor center (~1.0s to melt a 25 px pile)

ACCUMULATION_RATE = 9.0   # Base deposit volume per flake (calibrated for ~90 Medium flakes)
MAX_PILE_HEIGHT = 25.0    # Maximum mound height in logical px
NOISE_STRENGTH = 0.35     # Low-frequency uneven thickness modulation [0.0 .. 0.8]
END_TAPER_PX = 10.0       # Rounded taper distance at segment & occlusion edges

DOWNSAMPLE_STEP = 3       # Sample every 3 logical px for QPainterPath speed
MAX_SLOPE = 0.95          # ~43.5 deg angle-of-repose max height delta per px column
BASE_OVERLAP_PX = 1.5     # Base extends slightly below top_y to rest on window frame

# Precomputed variable-width Gaussian clumping kernels (radii 3, 5, 7, 9 px)
_BUMP_RADII: Tuple[int, ...] = (3, 5, 7, 9)
_GAUSS_KERNELS: List[np.ndarray] = []
for _rad in _BUMP_RADII:
    _kx = np.arange(-_rad, _rad + 1, dtype=np.float32)
    _k = np.exp(-0.5 * (_kx / max(1.2, _rad * 0.45)) ** 2).astype(np.float32)
    _k /= float(_k.sum())
    _GAUSS_KERNELS.append(_k)


class PuffParticle:
    """Small falling snow puff spawned when a piled window closes or minimizes."""

    __slots__ = ("x", "y", "vx", "vy", "radius", "life", "max_life", "alpha")

    def __init__(
        self,
        x: float,
        y: float,
        vx: float,
        vy: float,
        radius: float,
        max_life: float,
    ) -> None:
        self.x = x
        self.y = y
        self.vx = vx
        self.vy = vy
        self.radius = radius
        self.life = max_life
        self.max_life = max_life
        self.alpha = 220


class SurfacePile:
    """Height map and cached QPainterPaths for a single window/taskbar surface."""

    def __init__(self, surface: Surface) -> None:
        self.hwnd: int = surface.hwnd
        self.identity: Tuple[int, int, str] = surface.identity
        self.left: float = surface.left
        self.right: float = surface.right
        self.top_y: float = surface.top_y
        self.visible_segments: List[Tuple[float, float]] = list(surface.visible_segments)

        width = max(1, int(round(surface.right - surface.left)))
        self.heights: np.ndarray = np.zeros(width, dtype=np.float32)
        self.has_snow: bool = False
        self.dirty: bool = False

        self._rng = random.Random(self.hwnd ^ 0x5F3759DF)
        self._noise_profile: np.ndarray = self._build_noise_profile(width)
        self._contour_jitter: np.ndarray = self._build_contour_jitter(width)

        self._mound_path: QPainterPath = QPainterPath()
        self._top_line_path: QPainterPath = QPainterPath()
        self._shadow_path: QPainterPath = QPainterPath()
        self._grad_min_y: float = surface.top_y - 2.0
        self._grad_max_y: float = surface.top_y + BASE_OVERLAP_PX
        self._gradient: QLinearGradient = self._make_gradient(
            self._grad_min_y, self._grad_max_y
        )
        # Cached sparkle points: (x, y, phase, freq)
        self._sparkles: List[Tuple[float, float, float, float]] = []

    def _build_noise_profile(self, width: int) -> np.ndarray:
        """Low-frequency per-surface thickness modulation + slight middle bias."""
        if width <= 1:
            return np.ones(1, dtype=np.float32)
        u = np.linspace(0.0, 1.0, width, dtype=np.float32)
        p1 = self._rng.uniform(0.0, math.tau)
        p2 = self._rng.uniform(0.0, math.tau)
        p3 = self._rng.uniform(0.0, math.tau)
        wave = (
            0.55 * np.sin(u * math.tau * self._rng.uniform(1.5, 3.0) + p1)
            + 0.30 * np.sin(u * math.tau * self._rng.uniform(3.5, 6.5) + p2)
            + 0.15 * np.cos(u * math.tau * self._rng.uniform(7.0, 11.0) + p3)
        )
        # Middle-biased envelope (slightly deeper toward middle, thinner near ends)
        middle_env = 0.85 + 0.30 * np.sin(u * math.pi)
        profile = middle_env * (1.0 + NOISE_STRENGTH * wave)
        return np.clip(profile, 0.35, 1.55).astype(np.float32)

    def _build_contour_jitter(self, width: int) -> np.ndarray:
        """Deterministic tiny micro-bumps along the top contour (cached per pile)."""
        if width <= 1:
            return np.zeros(1, dtype=np.float32)
        u = np.arange(width, dtype=np.float32)
        p1 = self._rng.uniform(0.0, math.tau)
        p2 = self._rng.uniform(0.0, math.tau)
        jitter = 0.32 * np.sin(u * 0.42 + p1) + 0.18 * np.cos(u * 0.95 + p2)
        return jitter.astype(np.float32)

    @staticmethod
    def _make_gradient(min_y: float, max_y: float) -> QLinearGradient:
        grad = QLinearGradient(0.0, min_y, 0.0, max(min_y + 1.0, max_y))
        grad.setColorAt(0.0, QColor(255, 255, 255, 246))
        grad.setColorAt(0.55, QColor(238, 245, 253, 240))
        grad.setColorAt(1.0, QColor(220, 232, 248, 235))
        return grad

    def update_geometry(self, surface: Surface) -> None:
        """Update position, size, and visible segments from latest Surface."""
        moved = (
            abs(surface.left - self.left) > 0.25
            or abs(surface.top_y - self.top_y) > 0.25
        )
        segs_changed = surface.visible_segments != self.visible_segments

        new_w = max(1, int(round(surface.right - surface.left)))
        old_w = len(self.heights)
        resized = new_w != old_w

        if resized:
            if self.has_snow and old_w > 1:
                old_x = np.linspace(0.0, float(old_w - 1), old_w, dtype=np.float32)
                new_x = np.linspace(0.0, float(old_w - 1), new_w, dtype=np.float32)
                self.heights = np.interp(new_x, old_x, self.heights).astype(np.float32)
            else:
                self.heights = np.zeros(new_w, dtype=np.float32)
            self._noise_profile = self._build_noise_profile(new_w)
            self._contour_jitter = self._build_contour_jitter(new_w)

        self.left = surface.left
        self.right = surface.right
        self.top_y = surface.top_y
        self.visible_segments = list(surface.visible_segments)

        if self.has_snow and (moved or segs_changed or resized):
            self.dirty = True

    def is_x_visible(self, x: float) -> bool:
        """Return True if x lies within any currently visible segment."""
        for seg_l, seg_r in self.visible_segments:
            if seg_l <= x <= seg_r:
                return True
        return False

    def height_at(self, x: float) -> float:
        """Return pile height at overlay-local logical x."""
        col = int(x - self.left)
        if 0 <= col < len(self.heights):
            return float(self.heights[col])
        return 0.0

    def add_snow(self, x: float, amount: float) -> None:
        """Add a variable-width clumping snow bump modulated by surface noise."""
        n = len(self.heights)
        if n == 0:
            return

        col = int(round(x - self.left))
        if col < 0 or col >= n:
            return

        k_idx = self._rng.randrange(len(_BUMP_RADII))
        radius = _BUMP_RADII[k_idx]
        kernel = _GAUSS_KERNELS[k_idx]

        lo = max(0, col - radius)
        hi = min(n, col + radius + 1)
        k_lo = radius - (col - lo)
        k_hi = k_lo + (hi - lo)

        local_amount = amount * float(self._noise_profile[col])
        self.heights[lo:hi] += kernel[k_lo:k_hi] * local_amount

        # Local angle-of-repose relaxation (~45 deg) + soft rounding
        r_lo = max(0, lo - 4)
        r_hi = min(n, hi + 4)
        sub = self.heights[r_lo:r_hi]
        if len(sub) >= 3:
            for _ in range(4):
                diff = sub[:-1] - sub[1:]
                excess_r = np.maximum(0.0, diff - MAX_SLOPE) * 0.40
                excess_l = np.maximum(0.0, -diff - MAX_SLOPE) * 0.40
                sub[:-1] -= excess_r
                sub[1:] += excess_r
                sub[1:] -= excess_l
                sub[:-1] += excess_l

                interior = 0.12 * sub[:-2] + 0.76 * sub[1:-1] + 0.12 * sub[2:]
                sub[1:-1] = interior

        # Per-column max cap modulated subtly by noise profile so top isn't flat
        local_cap = np.minimum(MAX_PILE_HEIGHT, MAX_PILE_HEIGHT * (0.78 + 0.22 * self._noise_profile[r_lo:r_hi]))
        np.clip(self.heights[r_lo:r_hi], 0.0, local_cap, out=self.heights[r_lo:r_hi])
        self.has_snow = True
        self.dirty = True

    def melt_at(
        self, cursor_x: float, radius: float, rate: float, dt: float
    ) -> Tuple[float, float, float]:
        """Melt visible columns within radius of cursor_x using cosine falloff."""
        if not self.has_snow or not self.visible_segments or dt <= 0.0:
            return 0.0, cursor_x, cursor_x

        n = len(self.heights)
        total_melted = 0.0
        span_l_out = cursor_x + radius
        span_r_out = cursor_x - radius
        max_cut = rate * dt

        for seg_l, seg_r in self.visible_segments:
            if seg_r < cursor_x - radius or seg_l > cursor_x + radius:
                continue

            lo = max(0, int(math.ceil(max(seg_l, cursor_x - radius) - self.left)))
            hi = min(n, int(math.floor(min(seg_r, cursor_x + radius) - self.left)) + 1)
            if hi <= lo:
                continue

            cols = np.arange(lo, hi, dtype=np.float32)
            dist = np.abs((self.left + cols) - cursor_x)
            weights = 0.5 * (1.0 + np.cos(np.pi * np.minimum(1.0, dist / radius)))
            sub = self.heights[lo:hi]
            delta = np.minimum(sub, weights * max_cut)
            melted = float(np.sum(delta))
            if melted > 0.0:
                sub -= delta
                total_melted += melted
                span_l_out = min(span_l_out, self.left + lo)
                span_r_out = max(span_r_out, self.left + hi - 1)

        if total_melted > 0.0:
            if float(np.max(self.heights)) <= 0.03:
                self.heights.fill(0.0)
                self.has_snow = False
                self.dirty = False
                self._mound_path = QPainterPath()
                self._top_line_path = QPainterPath()
                self._shadow_path = QPainterPath()
                self._sparkles = []
            else:
                self.dirty = True

        return total_melted, span_l_out, span_r_out

    def rebuild_paths(self, rng: random.Random) -> None:
        """Rebuild cached QPainterPaths, gradient, and sparkle positions when dirty."""
        self.dirty = False
        mound = QPainterPath()
        top_line = QPainterPath()
        shadow = QPainterPath()
        sparkles: List[Tuple[float, float, float, float]] = []

        if not self.has_snow or not self.visible_segments:
            self._mound_path = mound
            self._top_line_path = top_line
            self._shadow_path = shadow
            self._sparkles = sparkles
            return

        n = len(self.heights)
        base_y = self.top_y + BASE_OVERLAP_PX
        left = self.left
        heights = self.heights
        min_y = base_y - 1.0

        for seg_l, seg_r in self.visible_segments:
            c_start = max(0, int(math.floor(seg_l - left)))
            c_end = min(n - 1, int(math.ceil(seg_r - left)))
            if c_end - c_start < 2:
                continue

            # Find contiguous runs of snow (> 0.15 px) within this visible segment
            run_start: int | None = None
            for c in range(c_start, c_end + 1):
                if float(heights[c]) > 0.15:
                    if run_start is None:
                        run_start = c
                else:
                    if run_start is not None:
                        run_min_y = self._append_run_path(
                            mound,
                            top_line,
                            shadow,
                            sparkles,
                            run_start,
                            c - 1,
                            c_start,
                            c_end,
                            left,
                            base_y,
                            rng,
                        )
                        min_y = min(min_y, run_min_y)
                        run_start = None
            if run_start is not None:
                run_min_y = self._append_run_path(
                    mound,
                    top_line,
                    shadow,
                    sparkles,
                    run_start,
                    c_end,
                    c_start,
                    c_end,
                    left,
                    base_y,
                    rng,
                )
                min_y = min(min_y, run_min_y)

        self._mound_path = mound
        self._top_line_path = top_line
        self._shadow_path = shadow
        self._sparkles = sparkles
        self._grad_min_y = min_y
        self._grad_max_y = base_y
        self._gradient = self._make_gradient(min_y, base_y)

    def _tapered_height(self, c: int, seg_c0: int, seg_c1: int) -> float:
        """Height at column c with rounded tapering at visible segment edges + micro-lump."""
        h = float(self.heights[c])
        if h <= 0.05:
            return 0.0
        dist_edge = min(c - seg_c0, seg_c1 - c)
        if dist_edge < END_TAPER_PX:
            taper = 0.5 * (1.0 - math.cos(math.pi * max(0.0, dist_edge) / END_TAPER_PX))
            h *= taper
        if h > 0.5:
            h = max(0.1, h + float(self._contour_jitter[c]) * min(1.0, h * 0.25))
        return h

    def _append_run_path(
        self,
        mound: QPainterPath,
        top_line: QPainterPath,
        shadow: QPainterPath,
        sparkles: List[Tuple[float, float, float, float]],
        c0: int,
        c1: int,
        seg_c0: int,
        seg_c1: int,
        left: float,
        base_y: float,
        rng: random.Random,
    ) -> float:
        if c1 - c0 < 1:
            return base_y

        x0 = left + c0
        x1 = left + c1
        min_y = base_y

        h0 = self._tapered_height(c0, seg_c0, seg_c1)
        y0 = self.top_y - h0

        mound.moveTo(x0, base_y)
        mound.lineTo(x0, y0)
        top_line.moveTo(x0, y0)
        shadow.moveTo(x0, base_y + 1.5)
        shadow.lineTo(x0, y0 + 1.5)
        min_y = min(min_y, y0)

        c = c0 + DOWNSAMPLE_STEP
        while c < c1:
            x = left + c
            hc = self._tapered_height(c, seg_c0, seg_c1)
            y = self.top_y - hc
            mound.lineTo(x, y)
            top_line.lineTo(x, y)
            shadow.lineTo(x, y + 1.5)
            if y < min_y:
                min_y = y
            c += DOWNSAMPLE_STEP

        h1 = self._tapered_height(c1, seg_c0, seg_c1)
        y1 = self.top_y - h1
        if y1 < min_y:
            min_y = y1

        mound.lineTo(x1, y1)
        mound.lineTo(x1, base_y)
        mound.closeSubpath()

        top_line.lineTo(x1, y1)

        shadow.lineTo(x1, y1 + 1.5)
        shadow.lineTo(x1, base_y + 1.5)
        shadow.closeSubpath()

        # Subtle twinkling sparkles on taller mounds
        run_len = c1 - c0
        if run_len >= 16 and len(sparkles) < 10:
            num_sp = min(3, max(1, run_len // 70))
            for _ in range(num_sp):
                sc = rng.randint(c0 + 3, c1 - 3)
                sh = float(self.heights[sc])
                if sh >= 2.0:
                    sx = left + sc
                    sy = self.top_y - sh * rng.uniform(0.35, 0.85)
                    sparkles.append(
                        (sx, sy, rng.uniform(0.0, math.tau), rng.uniform(2.0, 4.2))
                    )
        return min_y

    def draw(self, painter: QPainter, elapsed: float, rng: random.Random) -> None:
        if not self.has_snow or not self.visible_segments:
            return
        if self.dirty:
            self.rebuild_paths(rng)
        if self._mound_path.isEmpty():
            return

        # 1. Soft cool-blue contact shadow under the base on the window edge
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(150, 182, 220, 75))
        painter.drawPath(self._shadow_path)

        # 2. Main snow mound with vertical white -> light blue-grey gradient
        painter.setBrush(self._gradient)
        painter.drawPath(self._mound_path)

        # 3. Powder feathering + top highlight line along the top contour
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(255, 255, 255, 195), 1.35, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        painter.drawPath(self._top_line_path)

        # 4. Tiny subtle twinkling sparkles
        if self._sparkles:
            painter.setPen(Qt.PenStyle.NoPen)
            for sx, sy, phase, freq in self._sparkles:
                twinkle = 0.5 + 0.5 * math.sin(elapsed * freq + phase)
                if twinkle > 0.40:
                    alpha = int(155 * (twinkle - 0.40) / 0.60)
                    painter.setBrush(QColor(255, 255, 255, alpha))
                    painter.drawEllipse(QPointF(sx, sy), 1.0, 1.0)


class HeightMapManager:
    """Tracks SurfacePiles by HWND, handles collisions, hover melt, puffs, and rendering."""

    def __init__(self, seed: int | None = None) -> None:
        self._piles: Dict[int, SurfacePile] = {}
        self._surfaces: List[Surface] = []
        self._draw_surfaces: List[Surface] = []
        self._puffs: List[PuffParticle] = []
        self._rng = random.Random(seed)
        self._elapsed: float = 0.0
        self._melt_drop_acc: float = 0.0
        self._melt_puff_acc: float = 0.0
        self.hit_count: int = 0

    @property
    def surfaces(self) -> List[Surface]:
        return self._surfaces

    def clear_all_snow(self, effects: EffectSystem | None = None) -> None:
        """Empty every pile and optionally spawn puff particles."""
        for pile in self._piles.values():
            if pile.has_snow:
                if effects is not None:
                    snow_cols = np.flatnonzero(pile.heights > 0.2)
                    if len(snow_cols) > 0:
                        step = max(1, len(snow_cols) // 12)
                        for col in snow_cols[::step]:
                            effects.spawn_puff(
                                pile.left + int(col),
                                pile.top_y - float(pile.heights[col]) * 0.5,
                            )
                pile.heights.fill(0.0)
                pile.has_snow = False
                pile.dirty = False
                pile._mound_path = QPainterPath()
                pile._top_line_path = QPainterPath()
                pile._shadow_path = QPainterPath()
                pile._sparkles = []
        self._refresh_draw_surfaces()

    def _refresh_draw_surfaces(self) -> None:
        self._draw_surfaces = [
            s
            for s in self._surfaces
            if (p := self._piles.get(s.hwnd)) is not None and p.has_snow
        ]

    def sync_surfaces(self, surfaces: List[Surface], open_hwnds: Set[int]) -> None:
        """Synchronize piles with latest z-ordered surfaces and spawn puffs for closed ones."""
        self._surfaces = surfaces
        seen_on_screen: Set[int] = set()

        for surf in surfaces:
            seen_on_screen.add(surf.hwnd)
            pile = self._piles.get(surf.hwnd)
            if pile is not None and pile.identity != surf.identity:
                # HWND was reused by a different window: drop old pile
                self._piles.pop(surf.hwnd)
                self._spawn_puffs_from_pile(pile)
                pile = None
            if pile is None:
                self._piles[surf.hwnd] = SurfacePile(surf)
            else:
                pile.update_geometry(surf)

        # Remove piles whose window was closed, minimized, cloaked, or moved off this monitor
        to_remove = [
            hwnd
            for hwnd in self._piles
            if hwnd not in seen_on_screen
        ]
        for hwnd in to_remove:
            pile = self._piles.pop(hwnd)
            if hwnd not in open_hwnds:
                self._spawn_puffs_from_pile(pile)

        self._refresh_draw_surfaces()

    def _spawn_puffs_from_pile(self, pile: SurfacePile) -> None:
        if not pile.has_snow:
            return
        max_h = float(np.max(pile.heights))
        if max_h < 0.3:
            return

        snow_cols = np.flatnonzero(pile.heights > 0.2)
        if len(snow_cols) == 0:
            return

        target_count = min(30, max(10, len(snow_cols) // 12))
        indices = np.linspace(0, len(snow_cols) - 1, target_count, dtype=int)
        rng = self._rng

        for idx in indices:
            col = int(snow_cols[idx])
            h = float(pile.heights[col])
            px = pile.left + col
            py = pile.top_y - h * rng.uniform(0.2, 0.9)
            vx = rng.uniform(-16.0, 16.0)
            vy = rng.uniform(28.0, 62.0)
            radius = rng.uniform(1.2, 2.4)
            life = rng.uniform(0.8, 1.4)
            self._puffs.append(PuffParticle(px, py, vx, vy, radius, life))

    def try_collide_flake(
        self, x: float, prev_y: float, y: float, amount: float
    ) -> bool:
        """Swept collision check against visible surface segments."""
        for surf in self._surfaces:
            if x < surf.left or x > surf.right:
                continue
            if y < surf.top_y - MAX_PILE_HEIGHT or prev_y > surf.top_y + 4.0:
                continue
            pile = self._piles.get(surf.hwnd)
            if pile is None or not pile.is_x_visible(x):
                continue

            surface_y = surf.top_y - pile.height_at(x)
            if prev_y - 2.0 <= surface_y <= y + 2.0 or (
                surface_y <= y <= surf.top_y + 4.0
            ):
                self.hit_count += 1
                was_empty = not pile.has_snow
                pile.add_snow(x, amount)
                if was_empty and pile.has_snow:
                    self._refresh_draw_surfaces()
                return True
        return False

    def apply_hover_melt(
        self, cursor_x: float, cursor_y: float, dt: float, effects: EffectSystem
    ) -> bool:
        """Melt only the single visible pile under the cursor and spawn melt particles."""
        if not MELT_ENABLED or dt <= 0.0 or not self._draw_surfaces:
            effects.set_glow(False, cursor_x, cursor_y, dt)
            return False

        melted_any = False
        for surf in self._draw_surfaces:
            if cursor_x < surf.left or cursor_x > surf.right:
                continue
            pile = self._piles.get(surf.hwnd)
            if pile is None or not pile.has_snow:
                continue
            if not pile.is_x_visible(cursor_x):
                continue

            surface_y = surf.top_y - pile.height_at(cursor_x)
            if not (
                surface_y - MELT_TRIGGER_DIST
                <= cursor_y
                <= max(surf.top_y, surface_y) + MELT_TRIGGER_DIST
            ):
                continue

            melted_total, span_l, span_r = pile.melt_at(
                cursor_x, MELT_RADIUS, MELT_RATE, dt
            )
            if melted_total > 0.0:
                melted_any = True
                if not pile.has_snow:
                    self._refresh_draw_surfaces()

                self._melt_drop_acc += melted_total * 0.18
                self._melt_puff_acc += melted_total * 0.11

                rng = self._rng
                while self._melt_drop_acc >= 1.0:
                    self._melt_drop_acc -= 1.0
                    sx = rng.uniform(span_l, span_r) if span_r > span_l else cursor_x
                    sy = surf.top_y - pile.height_at(sx) * rng.uniform(0.1, 0.7)
                    effects.spawn_droplet(sx, sy)

                while self._melt_puff_acc >= 1.0:
                    self._melt_puff_acc -= 1.0
                    sx = rng.uniform(span_l, span_r) if span_r > span_l else cursor_x
                    sy = surf.top_y - pile.height_at(sx) * rng.uniform(0.4, 1.0)
                    effects.spawn_puff(sx, sy)

            break

        effects.set_glow(melted_any, cursor_x, cursor_y, dt)
        return melted_any

    def update(self, dt: float) -> None:
        self._elapsed += dt
        if not self._puffs:
            return

        alive: List[PuffParticle] = []
        for p in self._puffs:
            p.life -= dt
            if p.life > 0.0:
                p.x += p.vx * dt
                p.y += p.vy * dt
                p.vy += 18.0 * dt
                p.alpha = int(220 * (p.life / p.max_life))
                alive.append(p)
        self._puffs = alive

    def draw(self, painter: QPainter) -> None:
        for surf in self._draw_surfaces:
            pile = self._piles.get(surf.hwnd)
            if pile is not None and pile.has_snow:
                pile.draw(painter, self._elapsed, self._rng)

        if self._puffs:
            painter.setPen(Qt.PenStyle.NoPen)
            for p in self._puffs:
                painter.setBrush(QColor(246, 251, 255, max(0, p.alpha)))
                painter.drawEllipse(QPointF(p.x, p.y), p.radius, p.radius)

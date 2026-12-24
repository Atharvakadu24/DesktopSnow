"""Snow particle simulation and pre-rendered sprite cache for DesktopSnow."""

from __future__ import annotations

import math
import random
from enum import Enum
from typing import TYPE_CHECKING, Dict, List, Tuple

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap, QRadialGradient

if TYPE_CHECKING:
    from .effects import EffectSystem
    from .height_map import HeightMapManager

# ---------------------------------------------------------------------------
# Tunable snowfall constants
# ---------------------------------------------------------------------------
COUNTS: Dict[str, int] = {
    "Light": 58,
    "Medium": 105,
    "Heavy": 170,
}

# Depth layer weights (must sum to 1.0): far (1-2 px), mid (2-3 px), near (3-4 px)
SIZE_WEIGHTS: Dict[str, float] = {
    "far": 0.70,
    "mid": 0.25,
    "near": 0.05,
}

# Logical diameter ranges (px) per depth layer (nothing above 4.0 px)
SIZE_RANGES: Dict[str, Tuple[float, float]] = {
    "far": (1.0, 2.0),
    "mid": (2.0, 3.0),
    "near": (3.0, 4.0),
}

# Fall speed ranges (logical px/s) per depth layer
SPEED_RANGES: Dict[str, Tuple[float, float]] = {
    "far": (25.0, 45.0),
    "mid": (45.0, 75.0),
    "near": (75.0, 110.0),
}

# Base opacity ranges per depth layer (near flakes are slightly softer/DOF)
OPACITY_RANGES: Dict[str, Tuple[float, float]] = {
    "far": (0.22, 0.44),
    "mid": (0.48, 0.74),
    "near": (0.36, 0.58),
}

# Blue-white tint palette (pure white to cool ice-white)
TINT_COLORS: Tuple[Tuple[int, int, int], ...] = (
    (255, 255, 255),
    (246, 250, 255),
    (235, 244, 255),
)


class SnowIntensity(Enum):
    """Snowfall density presets (base flakes per 1920x1080 screen)."""

    LIGHT = ("Light", COUNTS["Light"])
    MEDIUM = ("Medium", COUNTS["Medium"])
    HEAVY = ("Heavy", COUNTS["Heavy"])

    def __init__(self, label: str, flakes_per_1080p: int) -> None:
        self.label = label
        self.flakes_per_1080p = flakes_per_1080p


class FlakeSpriteBank:
    """Pre-rendered snowflake pixmap bank with size, shape, tint, and rotation variants.

    All sprites are generated once per DPR to avoid per-frame allocations.
    """

    # Logical diameters (px) grouped by depth layer:
    # 0..2 = far (1.0-2.0 px), 3..4 = mid (2.4-3.0 px), 5..6 = near (3.6-4.2 px)
    DIAMETERS: Tuple[float, ...] = (1.1, 1.5, 1.9, 2.4, 3.0, 3.6, 4.2)
    LAYER_SIZE_INDICES: Dict[str, Tuple[int, ...]] = {
        "far": (0, 1, 2),
        "mid": (3, 4),
        "near": (5, 6),
    }

    VARIANT_ROUND = 0
    VARIANT_ELONGATED = 1
    VARIANT_CRYSTAL = 2
    ROTATION_STEPS = 12  # Pre-rendered rotation frames for non-round sprites

    def __init__(self, dpr: float = 1.0) -> None:
        self.dpr = max(1.0, float(dpr))
        # _sprites[size_idx][tint_idx][variant_idx] -> list of QPixmap (1 for round, ROTATION_STEPS otherwise)
        self._sprites: List[List[List[List[QPixmap]]]] = []
        self._half_sizes: List[int] = []
        self._build_sprites()

    def _build_sprites(self) -> None:
        for size_idx, diameter in enumerate(self.DIAMETERS):
            is_near = size_idx >= 5
            # Add soft padding so radial blur / rotation never clips against edges.
            pad = 3.0 if is_near else 2.0
            logical_dim = max(4, int(math.ceil(diameter + pad * 2.0)))
            if logical_dim % 2 != 0:
                logical_dim += 1
            self._half_sizes.append(logical_dim // 2)

            pixel_dim = max(4, int(round(logical_dim * self.dpr)))
            center = pixel_dim / 2.0
            radius_px = (diameter * 0.5) * self.dpr

            tint_list: List[List[List[QPixmap]]] = []
            for r, g, b in TINT_COLORS:
                variants: List[List[QPixmap]] = [
                    [self._render_round(pixel_dim, center, radius_px, r, g, b, is_near)],
                    [
                        self._render_elongated(
                            pixel_dim,
                            center,
                            radius_px,
                            r,
                            g,
                            b,
                            is_near,
                            angle_deg=step * (180.0 / self.ROTATION_STEPS),
                        )
                        for step in range(self.ROTATION_STEPS)
                    ],
                ]
                if is_near:
                    variants.append(
                        [
                            self._render_crystal(
                                pixel_dim,
                                center,
                                radius_px,
                                r,
                                g,
                                b,
                                angle_deg=step * (60.0 / self.ROTATION_STEPS),
                            )
                            for step in range(self.ROTATION_STEPS)
                        ]
                    )
                tint_list.append(variants)
            self._sprites.append(tint_list)

    def _new_pixmap(self, pixel_dim: int) -> QPixmap:
        pixmap = QPixmap(pixel_dim, pixel_dim)
        pixmap.fill(Qt.GlobalColor.transparent)
        return pixmap

    def _finalize_pixmap(self, pixmap: QPixmap) -> QPixmap:
        pixmap.setDevicePixelRatio(self.dpr)
        return pixmap

    def _render_round(
        self,
        pixel_dim: int,
        center: float,
        radius_px: float,
        r: int,
        g: int,
        b: int,
        is_near: bool,
    ) -> QPixmap:
        pixmap = self._new_pixmap(pixel_dim)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        # Near flakes use a softer falloff to mimic shallow depth-of-field blur.
        blur_radius = radius_px * (1.45 if is_near else 1.2)
        grad = QRadialGradient(center, center, blur_radius)
        grad.setColorAt(0.0, QColor(r, g, b, 225 if is_near else 245))
        grad.setColorAt(0.35 if is_near else 0.45, QColor(r, g, b, 130 if is_near else 170))
        grad.setColorAt(1.0, QColor(r, g, b, 0))

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(grad)
        painter.drawEllipse(0, 0, pixel_dim, pixel_dim)
        painter.end()
        return self._finalize_pixmap(pixmap)

    def _render_elongated(
        self,
        pixel_dim: int,
        center: float,
        radius_px: float,
        r: int,
        g: int,
        b: int,
        is_near: bool,
        angle_deg: float,
    ) -> QPixmap:
        pixmap = self._new_pixmap(pixel_dim)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.translate(center, center)
        painter.rotate(angle_deg)
        painter.scale(1.22, 0.78)

        blur_radius = radius_px * (1.4 if is_near else 1.18)
        grad = QRadialGradient(0.0, 0.0, blur_radius)
        grad.setColorAt(0.0, QColor(r, g, b, 220 if is_near else 240))
        grad.setColorAt(0.4, QColor(r, g, b, 125 if is_near else 160))
        grad.setColorAt(1.0, QColor(r, g, b, 0))

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(grad)
        painter.drawEllipse(QPointF(0.0, 0.0), blur_radius, blur_radius)
        painter.end()
        return self._finalize_pixmap(pixmap)

    def _render_crystal(
        self,
        pixel_dim: int,
        center: float,
        radius_px: float,
        r: int,
        g: int,
        b: int,
        angle_deg: float,
    ) -> QPixmap:
        """Tiny six-point crystal sparkle at very low contrast with soft halo."""
        pixmap = self._new_pixmap(pixel_dim)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        # Soft blurred halo base
        halo_radius = radius_px * 1.45
        grad = QRadialGradient(center, center, halo_radius)
        grad.setColorAt(0.0, QColor(r, g, b, 150))
        grad.setColorAt(0.45, QColor(r, g, b, 70))
        grad.setColorAt(1.0, QColor(r, g, b, 0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(grad)
        painter.drawEllipse(0, 0, pixel_dim, pixel_dim)

        # Subtle low-contrast 6-point crystal arms
        pen = QPen(QColor(r, g, b, 125))
        pen.setWidthF(max(0.8, 0.75 * self.dpr))
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)

        arm_len = radius_px * 1.05
        base_rad = math.radians(angle_deg)
        for i in range(3):
            theta = base_rad + i * (math.pi / 3.0)
            dx = math.cos(theta) * arm_len
            dy = math.sin(theta) * arm_len
            painter.drawLine(
                QPointF(center - dx, center - dy),
                QPointF(center + dx, center + dy),
            )

        painter.end()
        return self._finalize_pixmap(pixmap)

    def get_frames(
        self, size_idx: int, tint_idx: int, variant_idx: int
    ) -> Tuple[List[QPixmap], int]:
        """Return (frame_list, half_logical_size) for the given sprite indices."""
        return self._sprites[size_idx][tint_idx][variant_idx], self._half_sizes[size_idx]


class Flake:
    """Single snowflake state using __slots__ for zero per-frame allocations."""

    __slots__ = (
        "x",
        "y",
        "fall_speed",
        "wind_factor",
        "flutter_amp1",
        "flutter_freq1",
        "flutter_phase1",
        "flutter_amp2",
        "flutter_freq2",
        "flutter_phase2",
        "noise_val",
        "noise_target",
        "noise_timer",
        "base_opacity",
        "shimmer_freq",
        "shimmer_phase",
        "opacity",
        "rot_phase",
        "rot_speed",
        "snow_amount",
        "frames",
        "frame_count",
        "half_size",
        "sprite",
    )

    def __init__(self) -> None:
        self.x: float = 0.0
        self.y: float = 0.0
        self.fall_speed: float = 0.0
        self.wind_factor: float = 0.0
        self.flutter_amp1: float = 0.0
        self.flutter_freq1: float = 0.0
        self.flutter_phase1: float = 0.0
        self.flutter_amp2: float = 0.0
        self.flutter_freq2: float = 0.0
        self.flutter_phase2: float = 0.0
        self.noise_val: float = 0.0
        self.noise_target: float = 0.0
        self.noise_timer: float = 0.0
        self.base_opacity: float = 0.5
        self.shimmer_freq: float = 0.0
        self.shimmer_phase: float = 0.0
        self.opacity: float = 0.5
        self.rot_phase: float = 0.0
        self.rot_speed: float = 0.0
        self.snow_amount: float = 0.5
        self.frames: List[QPixmap] = []
        self.frame_count: int = 1
        self.half_size: int = 4
        self.sprite: QPixmap | None = None


class SnowSystem:
    """Manages layered snowfall physics, gusty wind, turbulence, and rendering."""

    REFERENCE_AREA = 1920.0 * 1080.0
    SPAWN_MARGIN = 18.0

    def __init__(
        self,
        width: int,
        height: int,
        sprite_bank: FlakeSpriteBank,
        intensity: SnowIntensity = SnowIntensity.MEDIUM,
        height_map: HeightMapManager | None = None,
        effects: EffectSystem | None = None,
        seed: int | None = None,
    ) -> None:
        self._width = max(1, int(width))
        self._height = max(1, int(height))
        self._sprite_bank = sprite_bank
        self._intensity = intensity
        self._height_map = height_map
        self._effects = effects
        self._rng = random.Random(seed)
        self._elapsed: float = self._rng.uniform(0.0, 120.0)
        self._wind: float = 0.0
        self._flakes: List[Flake] = []
        self._rebuild_flakes()

    @property
    def intensity(self) -> SnowIntensity:
        return self._intensity

    def set_intensity(self, intensity: SnowIntensity) -> None:
        if intensity is self._intensity:
            return
        self._intensity = intensity
        self._rebuild_flakes()

    def resize(
        self, width: int, height: int, sprite_bank: FlakeSpriteBank | None = None
    ) -> None:
        new_w = max(1, int(width))
        new_h = max(1, int(height))
        bank_changed = sprite_bank is not None and sprite_bank is not self._sprite_bank
        if sprite_bank is not None:
            self._sprite_bank = sprite_bank
        if new_w == self._width and new_h == self._height and not bank_changed:
            return
        self._width = new_w
        self._height = new_h
        self._rebuild_flakes()

    def _target_flake_count(self) -> int:
        dpr = self._sprite_bank.dpr
        area_ratio = (self._width * dpr * self._height * dpr) / self.REFERENCE_AREA
        scaled = int(round(self._intensity.flakes_per_1080p * area_ratio))
        return max(15, scaled)

    def _rebuild_flakes(self) -> None:
        target = self._target_flake_count()
        current = len(self._flakes)

        if current < target:
            for _ in range(target - current):
                flake = Flake()
                self._init_flake(flake, initial_fill=True)
                self._flakes.append(flake)
        elif current > target:
            del self._flakes[target:]

    def _pick_layer(self) -> str:
        roll = self._rng.random()
        far_w = SIZE_WEIGHTS["far"]
        mid_w = SIZE_WEIGHTS["mid"]
        if roll < far_w:
            return "far"
        if roll < far_w + mid_w:
            return "mid"
        return "near"

    def _init_flake(self, flake: Flake, initial_fill: bool) -> None:
        rng = self._rng
        layer = self._pick_layer()
        layer_t = rng.random()  # Within-layer depth variation [0, 1]

        size_choices = self._sprite_bank.LAYER_SIZE_INDICES[layer]
        size_idx = size_choices[min(len(size_choices) - 1, int(layer_t * len(size_choices)))]
        tint_idx = rng.randrange(len(TINT_COLORS))

        if layer == "near":
            # Near flakes: mix of soft round, elongated, and subtle crystal sparkle.
            v_roll = rng.random()
            if v_roll < 0.45:
                variant_idx = FlakeSpriteBank.VARIANT_ROUND
            elif v_roll < 0.80:
                variant_idx = FlakeSpriteBank.VARIANT_ELONGATED
            else:
                variant_idx = FlakeSpriteBank.VARIANT_CRYSTAL
        else:
            variant_idx = (
                FlakeSpriteBank.VARIANT_ROUND
                if rng.random() < 0.65
                else FlakeSpriteBank.VARIANT_ELONGATED
            )

        frames, half_size = self._sprite_bank.get_frames(size_idx, tint_idx, variant_idx)
        flake.frames = frames
        flake.frame_count = len(frames)
        flake.half_size = half_size
        flake.rot_phase = rng.uniform(0.0, float(flake.frame_count))
        flake.rot_speed = (
            rng.uniform(-1.6, 1.6) if flake.frame_count > 1 else 0.0
        )
        flake.sprite = frames[int(flake.rot_phase) % flake.frame_count]

        min_spd, max_spd = SPEED_RANGES[layer]
        flake.fall_speed = min_spd + layer_t * (max_spd - min_spd)
        diameter = self._sprite_bank.DIAMETERS[size_idx]
        from .height_map import ACCUMULATION_RATE
        flake.snow_amount = ACCUMULATION_RATE * (0.55 + 0.30 * diameter)

        min_op, max_op = OPACITY_RANGES[layer]
        flake.base_opacity = min_op + layer_t * (max_op - min_op)
        flake.shimmer_freq = rng.uniform(0.5, 1.4)
        flake.shimmer_phase = rng.uniform(0.0, math.tau)
        flake.opacity = flake.base_opacity

        if layer == "far":
            flake.wind_factor = 0.25 + layer_t * 0.20
            flutter_scale = 0.45
        elif layer == "mid":
            flake.wind_factor = 0.55 + layer_t * 0.30
            flutter_scale = 0.85
        else:
            flake.wind_factor = 0.95 + layer_t * 0.30
            flutter_scale = 1.15

        # Dual-frequency flutter + slowly wandering per-flake noise
        flake.flutter_amp1 = rng.uniform(5.0, 12.0) * flutter_scale
        flake.flutter_freq1 = rng.uniform(0.8, 1.6)
        flake.flutter_phase1 = rng.uniform(0.0, math.tau)
        flake.flutter_amp2 = rng.uniform(2.5, 6.5) * flutter_scale
        flake.flutter_freq2 = rng.uniform(1.9, 3.4)
        flake.flutter_phase2 = rng.uniform(0.0, math.tau)

        flake.noise_val = 0.0
        flake.noise_target = rng.uniform(-10.0, 10.0) * flutter_scale
        flake.noise_timer = rng.uniform(0.8, 2.5)

        flake.x = rng.uniform(-self.SPAWN_MARGIN, self._width + self.SPAWN_MARGIN)
        if initial_fill:
            flake.y = rng.uniform(-self.SPAWN_MARGIN, self._height)
        else:
            flake.y = -half_size - rng.uniform(2.0, self.SPAWN_MARGIN)

    def _compute_gusty_wind(self, t: float) -> float:
        """Slow base wind with occasional soft gusts that ease in and out."""
        base_wind = 8.0 * math.sin(t * 0.09) + 4.0 * math.cos(t * 0.043 + 0.8)
        # Smooth raised-cosine gust envelope that swells gently every ~25s
        gust_wave = 0.5 - 0.5 * math.cos(t * 0.25)
        gust_envelope = gust_wave * gust_wave * gust_wave
        gust_dir = math.sin(t * 0.065 + 1.1)
        return base_wind + gust_envelope * 26.0 * gust_dir

    def update(self, dt: float) -> None:
        """Advance all snowflakes by dt seconds in-place."""
        if dt <= 0.0:
            return

        self._elapsed += dt
        t = self._elapsed
        wind = self._compute_gusty_wind(t)
        self._wind = wind

        w = float(self._width)
        h = float(self._height)
        margin = self.SPAWN_MARGIN
        wrap_span = w + margin * 2.0
        rng = self._rng
        noise_lerp = min(1.0, dt * 1.4)

        for flake in self._flakes:
            # Update slowly wandering per-flake noise
            flake.noise_timer -= dt
            if flake.noise_timer <= 0.0:
                flake.noise_target = rng.uniform(-10.0, 10.0) * flake.wind_factor
                flake.noise_timer = rng.uniform(1.2, 3.0)
            flake.noise_val += (flake.noise_target - flake.noise_val) * noise_lerp

            # Dual-sine flutter
            flutter = (
                math.sin(t * flake.flutter_freq1 + flake.flutter_phase1)
                * flake.flutter_amp1
                + math.sin(t * flake.flutter_freq2 + flake.flutter_phase2)
                * flake.flutter_amp2
            )

            # Shared gentle spatial turbulence field over x, y, and time
            turb = (
                math.sin(flake.x * 0.0045 + t * 0.42)
                * math.cos(flake.y * 0.0035 - t * 0.26)
                * 14.0
                + math.sin(flake.x * 0.009 - t * 0.55 + flake.y * 0.004) * 6.0
            )

            vx = (wind + turb) * flake.wind_factor + flutter + flake.noise_val
            prev_y = flake.y
            flake.x += vx * dt
            flake.y += flake.fall_speed * dt

            # Subtle +-15% opacity shimmer
            flake.opacity = flake.base_opacity * (
                1.0 + 0.15 * math.sin(t * flake.shimmer_freq + flake.shimmer_phase)
            )

            # Slow rotation for non-round sprites
            if flake.frame_count > 1:
                flake.rot_phase = (flake.rot_phase + flake.rot_speed * dt) % flake.frame_count
                flake.sprite = flake.frames[int(flake.rot_phase)]

            if (
                self._height_map is not None
                and self._height_map.try_collide_flake(
                    flake.x, prev_y, flake.y, flake.snow_amount
                )
            ):
                self._init_flake(flake, initial_fill=False)
            elif flake.y - flake.half_size > h:
                self._init_flake(flake, initial_fill=False)
            elif flake.x < -margin:
                flake.x += wrap_span
            elif flake.x > w + margin:
                flake.x -= wrap_span

        if self._height_map is not None:
            self._height_map.update(dt)
        if self._effects is not None:
            self._effects.update(dt)

    def draw(self, painter: QPainter) -> None:
        """Draw snow piles, puff particles, falling flakes, and melt effects."""
        if self._height_map is not None:
            self._height_map.draw(painter)
        for flake in self._flakes:
            sprite = flake.sprite
            if sprite is not None:
                half = flake.half_size
                painter.setOpacity(flake.opacity)
                painter.drawPixmap(int(flake.x) - half, int(flake.y) - half, sprite)
        painter.setOpacity(1.0)
        if self._effects is not None:
            self._effects.draw(painter)

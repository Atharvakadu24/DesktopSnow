"""Pre-allocated particle pool and pre-rendered sprites for melt droplets, puffs, and glow."""

from __future__ import annotations

import math
import random
from typing import List

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap, QPolygonF, QRadialGradient

MAX_EFFECT_PARTICLES = 250
SLEIGH_INTERVAL_RANGE = (180.0, 300.0)  # Seconds between rare Santa sleigh appearances

TYPE_DROPLET = 0
TYPE_PUFF = 1
TYPE_EXHAUST = 2


class EffectSpriteBank:
    """Pre-rendered sprites for water droplets, melt puffs, and cursor glow ring."""

    DROPLET_HALF = 2
    PUFF_HALF = 4
    GLOW_HALF = 38

    def __init__(self, dpr: float = 1.0) -> None:
        self.dpr = max(1.0, float(dpr))
        self.droplet_sprites: List[QPixmap] = []
        self.puff_sprites: List[QPixmap] = []
        self.exhaust_sprite: QPixmap = QPixmap()
        self.glow_sprite: QPixmap = QPixmap()
        self._build_sprites()

    def _build_sprites(self) -> None:
        # 2 droplet sizes (1-2 logical px)
        for radius in (0.7, 1.1):
            dim = self.DROPLET_HALF * 2
            pdim = max(4, int(round(dim * self.dpr)))
            c = pdim / 2.0
            pix = QPixmap(pdim, pdim)
            pix.fill(Qt.GlobalColor.transparent)
            p = QPainter(pix)
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            grad = QRadialGradient(c, c, radius * 1.4 * self.dpr)
            grad.setColorAt(0.0, QColor(180, 224, 255, 235))
            grad.setColorAt(0.6, QColor(145, 205, 250, 175))
            grad.setColorAt(1.0, QColor(135, 198, 248, 0))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(grad)
            p.drawEllipse(0, 0, pdim, pdim)
            p.end()
            pix.setDevicePixelRatio(self.dpr)
            self.droplet_sprites.append(pix)

        # 2 soft white puff sizes
        for radius in (1.8, 2.8):
            dim = self.PUFF_HALF * 2
            pdim = max(6, int(round(dim * self.dpr)))
            c = pdim / 2.0
            pix = QPixmap(pdim, pdim)
            pix.fill(Qt.GlobalColor.transparent)
            p = QPainter(pix)
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            grad = QRadialGradient(c, c, radius * 1.35 * self.dpr)
            grad.setColorAt(0.0, QColor(255, 255, 255, 210))
            grad.setColorAt(0.5, QColor(242, 249, 255, 110))
            grad.setColorAt(1.0, QColor(235, 245, 255, 0))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(grad)
            p.drawEllipse(0, 0, pdim, pdim)
            p.end()
            pix.setDevicePixelRatio(self.dpr)
            self.puff_sprites.append(pix)

        # Subtle cool-blue glow ring (alpha < 40)
        dim = self.GLOW_HALF * 2
        pdim = max(16, int(round(dim * self.dpr)))
        c = pdim / 2.0
        pix = QPixmap(pdim, pdim)
        pix.fill(Qt.GlobalColor.transparent)
        p = QPainter(pix)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r_px = (self.GLOW_HALF - 2) * self.dpr
        grad = QRadialGradient(c, c, r_px)
        grad.setColorAt(0.0, QColor(150, 210, 255, 0))
        grad.setColorAt(0.55, QColor(150, 210, 255, 12))
        grad.setColorAt(0.80, QColor(160, 218, 255, 34))
        grad.setColorAt(0.92, QColor(160, 218, 255, 16))
        grad.setColorAt(1.0, QColor(160, 218, 255, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(grad)
        p.drawEllipse(0, 0, pdim, pdim)
        p.end()
        pix.setDevicePixelRatio(self.dpr)
        self.glow_sprite = pix

        # Soft grey exhaust puff sprite
        dim = self.PUFF_HALF * 2
        pdim = max(6, int(round(dim * self.dpr)))
        c = pdim / 2.0
        epix = QPixmap(pdim, pdim)
        epix.fill(Qt.GlobalColor.transparent)
        ep = QPainter(epix)
        ep.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        egrad = QRadialGradient(c, c, 2.8 * self.dpr)
        egrad.setColorAt(0.0, QColor(145, 155, 168, 175))
        egrad.setColorAt(0.6, QColor(130, 140, 152, 85))
        egrad.setColorAt(1.0, QColor(120, 130, 142, 0))
        ep.setPen(Qt.PenStyle.NoPen)
        ep.setBrush(egrad)
        ep.drawEllipse(0, 0, pdim, pdim)
        ep.end()
        epix.setDevicePixelRatio(self.dpr)
        self.exhaust_sprite = epix


class EffectSystem:
    """Pooled NumPy particle system (max 250) and smooth cursor melt glow."""

    def __init__(self, sprite_bank: EffectSpriteBank, seed: int | None = None) -> None:
        self._bank = sprite_bank
        self._rng = random.Random(seed)
        self._count: int = 0

        # Pre-allocated contiguous NumPy arrays (zero per-frame allocations)
        n = MAX_EFFECT_PARTICLES
        self._x = np.zeros(n, dtype=np.float32)
        self._y = np.zeros(n, dtype=np.float32)
        self._vx = np.zeros(n, dtype=np.float32)
        self._vy = np.zeros(n, dtype=np.float32)
        self._life = np.zeros(n, dtype=np.float32)
        self._max_life = np.ones(n, dtype=np.float32)
        self._kind = np.zeros(n, dtype=np.uint8)
        self._variant = np.zeros(n, dtype=np.uint8)

        # Smoothly faded cursor glow state
        self._glow_alpha: float = 0.0
        self._glow_x: float = 0.0
        self._glow_y: float = 0.0

    def set_sprite_bank(self, sprite_bank: EffectSpriteBank) -> None:
        self._bank = sprite_bank

    @property
    def particle_count(self) -> int:
        return self._count

    def set_glow(self, active: bool, x: float, y: float, dt: float) -> None:
        if active:
            self._glow_x = x
            self._glow_y = y
            self._glow_alpha = min(1.0, self._glow_alpha + dt * 7.5)
        else:
            self._glow_alpha = max(0.0, self._glow_alpha - dt * 6.0)

    def spawn_droplet(self, x: float, y: float) -> None:
        idx = self._count
        if idx >= MAX_EFFECT_PARTICLES or (idx >= 180 and self._rng.random() < 0.5):
            return
        rng = self._rng
        self._x[idx] = x
        self._y[idx] = y
        self._vx[idx] = rng.uniform(-12.0, 12.0)
        self._vy[idx] = rng.uniform(15.0, 45.0)
        life = rng.uniform(0.35, 0.70)
        self._life[idx] = life
        self._max_life[idx] = life
        self._kind[idx] = TYPE_DROPLET
        self._variant[idx] = rng.randrange(len(self._bank.droplet_sprites))
        self._count = idx + 1

    def spawn_puff(self, x: float, y: float) -> None:
        idx = self._count
        if idx >= MAX_EFFECT_PARTICLES or (idx >= 180 and self._rng.random() < 0.5):
            return
        rng = self._rng
        self._x[idx] = x
        self._y[idx] = y
        self._vx[idx] = rng.uniform(-18.0, 18.0)
        self._vy[idx] = rng.uniform(-38.0, -14.0)
        life = rng.uniform(0.35, 0.65)
        self._life[idx] = life
        self._max_life[idx] = life
        self._kind[idx] = TYPE_PUFF
        self._variant[idx] = rng.randrange(len(self._bank.puff_sprites))
        self._count = idx + 1

    def spawn_exhaust(self, x: float, y: float) -> None:
        idx = self._count
        if idx >= MAX_EFFECT_PARTICLES or (idx >= 180 and self._rng.random() < 0.5):
            return
        rng = self._rng
        self._x[idx] = x
        self._y[idx] = y
        self._vx[idx] = rng.uniform(-22.0, -6.0)
        self._vy[idx] = rng.uniform(-34.0, -16.0)
        life = rng.uniform(0.45, 0.80)
        self._life[idx] = life
        self._max_life[idx] = life
        self._kind[idx] = TYPE_EXHAUST
        self._variant[idx] = 0
        self._count = idx + 1

    def update(self, dt: float) -> None:
        if dt <= 0.0 or self._count == 0:
            return

        c = self._count
        # Vectorized update on active slice [0:c]
        self._life[:c] -= dt
        self._x[:c] += self._vx[:c] * dt
        self._y[:c] += self._vy[:c] * dt

        # Gravity for droplets, gentle drag for puffs
        is_drop = self._kind[:c] == TYPE_DROPLET
        self._vy[:c] += np.where(is_drop, 230.0 * dt, 10.0 * dt)
        self._vx[:c] *= max(0.0, 1.0 - 1.5 * dt)

        # Compact dead particles in-place (swap-with-last loop only over dead indices)
        i = 0
        while i < self._count:
            if self._life[i] <= 0.0:
                last = self._count - 1
                if i != last:
                    self._x[i] = self._x[last]
                    self._y[i] = self._y[last]
                    self._vx[i] = self._vx[last]
                    self._vy[i] = self._vy[last]
                    self._life[i] = self._life[last]
                    self._max_life[i] = self._max_life[last]
                    self._kind[i] = self._kind[last]
                    self._variant[i] = self._variant[last]
                self._count = last
            else:
                i += 1

    def draw(self, painter: QPainter) -> None:
        if self._glow_alpha > 0.01:
            half_g = self._bank.GLOW_HALF
            painter.setOpacity(self._glow_alpha)
            painter.drawPixmap(
                int(self._glow_x) - half_g,
                int(self._glow_y) - half_g,
                self._bank.glow_sprite,
            )

        c = self._count
        if c > 0:
            droplets = self._bank.droplet_sprites
            puffs = self._bank.puff_sprites
            d_half = self._bank.DROPLET_HALF
            p_half = self._bank.PUFF_HALF

            for i in range(c):
                alpha = float(self._life[i] / self._max_life[i])
                if alpha <= 0.0:
                    continue
                painter.setOpacity(alpha)
                if self._kind[i] == TYPE_DROPLET:
                    painter.drawPixmap(
                        int(self._x[i]) - d_half,
                        int(self._y[i]) - d_half,
                        droplets[int(self._variant[i])],
                    )
                elif self._kind[i] == TYPE_EXHAUST:
                    painter.drawPixmap(
                        int(self._x[i]) - p_half,
                        int(self._y[i]) - p_half,
                        self._bank.exhaust_sprite,
                    )
                else:
                    painter.drawPixmap(
                        int(self._x[i]) - p_half,
                        int(self._y[i]) - p_half,
                        puffs[int(self._variant[i])],
                    )

        painter.setOpacity(1.0)


class SantaSleigh:
    """Rare, lightweight vector-drawn Santa sleigh crossing the top of the screen."""

    def __init__(self, seed: int | None = None) -> None:
        self._rng = random.Random(seed)
        self.enabled: bool = True
        self._active: bool = False
        self._timer: float = self._rng.uniform(*SLEIGH_INTERVAL_RANGE)
        self._x: float = 0.0
        self._y: float = 60.0
        self._dir: int = 1
        self._speed: float = 115.0
        self._t: float = 0.0

    def update(self, dt: float, screen_w: float) -> None:
        if not self.enabled or dt <= 0.0:
            self._active = False
            return

        self._t += dt
        if not self._active:
            self._timer -= dt
            if self._timer <= 0.0:
                self._active = True
                self._dir = 1 if self._rng.random() < 0.5 else -1
                self._x = -120.0 if self._dir > 0 else screen_w + 120.0
                self._y = self._rng.uniform(42.0, 82.0)
                self._timer = self._rng.uniform(*SLEIGH_INTERVAL_RANGE)
            return

        self._x += self._dir * self._speed * dt
        if (self._dir > 0 and self._x > screen_w + 140.0) or (
            self._dir < 0 and self._x < -140.0
        ):
            self._active = False

    def draw(self, painter: QPainter) -> None:
        if not self.enabled or not self._active:
            return

        bob = math.sin(self._t * 3.0) * 3.5
        painter.save()
        painter.translate(self._x, self._y + bob)
        if self._dir < 0:
            painter.scale(-1.0, 1.0)
        painter.setOpacity(0.75)

        # Sleigh body + runner
        painter.setPen(QPen(QColor(215, 175, 85), 1.4))
        painter.setBrush(QColor(175, 38, 42))
        sleigh = QPolygonF(
            [QPointF(-24, 4), QPointF(-10, 4), QPointF(-6, -4), QPointF(-22, -6)]
        )
        painter.drawPolygon(sleigh)
        painter.drawLine(QPointF(-26, 7), QPointF(-6, 7))

        # Reindeer silhouettes + lead glowing red nose
        painter.setPen(Qt.PenStyle.NoPen)
        for idx, rx in enumerate((8.0, 26.0, 44.0)):
            ry = math.sin(self._t * 6.0 + idx) * 1.5
            painter.setBrush(QColor(125, 85, 55))
            painter.drawRoundedRect(QRectF(rx, ry - 4.0, 10.0, 5.5), 2.0, 2.0)
            painter.drawEllipse(QPointF(rx + 10.0, ry - 5.0), 2.5, 2.5)
            if idx == 2:
                painter.setBrush(QColor(255, 65, 65))
                painter.drawEllipse(QPointF(rx + 12.5, ry - 5.0), 1.6, 1.6)

        painter.restore()
        painter.setOpacity(1.0)

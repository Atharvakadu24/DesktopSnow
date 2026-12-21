"""Pre-rendered vector QPixmap sprites and animated drawing for Minecraft-style snow golems."""

from __future__ import annotations

import math
from typing import Dict, List, Tuple

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
    QRadialGradient,
)

SCARF_COLORS: Tuple[Tuple[QColor, QColor], ...] = (
    (QColor(214, 48, 48), QColor(168, 28, 28)),     # Red
    (QColor(42, 162, 74), QColor(26, 120, 50)),     # Green
    (QColor(46, 122, 218), QColor(28, 86, 168)),    # Blue
    (QColor(235, 186, 36), QColor(188, 138, 18)),   # Yellow
)


class GolemSpriteSet:
    """Pre-rendered static parts for one golem scale, proportion, and scarf color."""

    def __init__(
        self,
        dpr: float,
        scale: float,
        scarf_idx: int,
        head_scale: float = 1.0,
        body_ratio: float = 1.0,
    ) -> None:
        self.dpr = max(1.0, float(dpr))
        self.scale = scale
        self.head_scale = head_scale
        self.body_ratio = body_ratio
        self.scarf_idx = scarf_idx % len(SCARF_COLORS)

        self.body_pix, self.body_w, self.body_h = self._render_body()
        self.head_pix, self.head_size = self._render_head()
        self.arm_pix, self.arm_w, self.arm_h = self._render_arm()
        self.shadow_pix, self.shadow_w, self.shadow_h = self._render_shadow()
        self.snowball_pix, self.snowball_half = self._render_snowball()

    def _make_pix(self, lw: int, lh: int) -> QPixmap:
        pw = max(2, int(round(lw * self.dpr)))
        ph = max(2, int(round(lh * self.dpr)))
        pix = QPixmap(pw, ph)
        pix.fill(Qt.GlobalColor.transparent)
        pix.setDevicePixelRatio(self.dpr)
        return pix

    def _render_shadow(self) -> Tuple[QPixmap, int, int]:
        lw = int(round(34 * self.scale))
        lh = int(round(10 * self.scale))
        pix = self._make_pix(lw, lh)
        p = QPainter(pix)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        grad = QRadialGradient(lw * 0.5, lh * 0.5, lw * 0.48)
        grad.setColorAt(0.0, QColor(40, 70, 110, 90))
        grad.setColorAt(0.65, QColor(50, 80, 120, 40))
        grad.setColorAt(1.0, QColor(50, 80, 120, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(grad)
        p.drawEllipse(QRectF(0, 0, lw, lh))
        p.end()
        return pix, lw, lh

    def _render_body(self) -> Tuple[QPixmap, int, int]:
        s = self.scale
        br = self.body_ratio
        lw = int(round(32 * s * max(1.0, br)))
        lh = int(round(38 * s))
        pix = self._make_pix(lw, lh)
        p = QPainter(pix)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        # Bottom snowball
        bot_r = 12.5 * s * br
        bot_cx, bot_cy = lw * 0.5, lh - bot_r - 1.0
        g_bot = QRadialGradient(bot_cx - 3.0 * s, bot_cy - 3.5 * s, bot_r * 1.4)
        g_bot.setColorAt(0.0, QColor(255, 255, 255))
        g_bot.setColorAt(0.65, QColor(238, 245, 254))
        g_bot.setColorAt(1.0, QColor(204, 220, 240))
        p.setPen(QPen(QColor(180, 200, 225, 130), 0.9))
        p.setBrush(g_bot)
        p.drawEllipse(QPointF(bot_cx, bot_cy), bot_r, bot_r * 0.92)

        # Top snowball (torso)
        top_r = 9.5 * s
        top_cx, top_cy = lw * 0.5, bot_cy - bot_r * 0.72 - top_r * 0.62
        g_top = QRadialGradient(top_cx - 2.5 * s, top_cy - 3.0 * s, top_r * 1.4)
        g_top.setColorAt(0.0, QColor(255, 255, 255))
        g_top.setColorAt(0.65, QColor(240, 247, 255))
        g_top.setColorAt(1.0, QColor(208, 224, 242))
        p.setBrush(g_top)
        p.drawEllipse(QPointF(top_cx, top_cy), top_r, top_r * 0.94)

        # Festive scarf collar at neck
        sc_main, sc_dark = SCARF_COLORS[self.scarf_idx]
        collar_rect = QRectF(
            top_cx - 9.0 * s, top_cy - top_r * 0.92, 18.0 * s, 4.8 * s
        )
        p.setPen(QPen(sc_dark, 0.8))
        p.setBrush(sc_main)
        p.drawRoundedRect(collar_rect, 2.2 * s, 2.2 * s)
        p.end()
        return pix, lw, lh

    def _render_head(self) -> Tuple[QPixmap, int]:
        s = self.scale * self.head_scale
        size = int(round(24 * s))
        pix = self._make_pix(size, size)
        p = QPainter(pix)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        # Little green stem on top
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(74, 128, 54))
        p.drawRoundedRect(QRectF(size * 0.44, 0.5 * s, 3.0 * s, 3.5 * s), 1.0, 1.0)

        # Carved pumpkin block (rounded square)
        box = QRectF(2.0 * s, 3.0 * s, size - 4.0 * s, size - 4.5 * s)
        grad = QLinearGradient(box.topLeft(), box.bottomRight())
        grad.setColorAt(0.0, QColor(245, 140, 38))
        grad.setColorAt(0.55, QColor(226, 108, 22))
        grad.setColorAt(1.0, QColor(186, 78, 12))
        p.setPen(QPen(QColor(138, 56, 8, 180), 1.0))
        p.setBrush(grad)
        p.drawRoundedRect(box, 3.5 * s, 3.5 * s)

        # Subtle pumpkin vertical ribs
        p.setPen(QPen(QColor(168, 70, 10, 80), 0.9))
        p.drawLine(
            QPointF(box.left() + box.width() * 0.30, box.top() + 1.5),
            QPointF(box.left() + box.width() * 0.30, box.bottom() - 1.5),
        )
        p.drawLine(
            QPointF(box.left() + box.width() * 0.70, box.top() + 1.5),
            QPointF(box.left() + box.width() * 0.70, box.bottom() - 1.5),
        )
        p.end()
        return pix, size

    def _render_arm(self) -> Tuple[QPixmap, int, int]:
        s = self.scale
        lw = int(round(16 * s))
        lh = int(round(10 * s))
        pix = self._make_pix(lw, lh)
        p = QPainter(pix)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        pen = QPen(QColor(107, 68, 35), max(1.5, 2.0 * s), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        # Main stick from left (shoulder) to right (hand)
        p.drawLine(QPointF(2.0 * s, 5.0 * s), QPointF(12.5 * s, 4.5 * s))
        # Tiny twig forks
        pen_twig = QPen(QColor(107, 68, 35), max(1.1, 1.4 * s), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        p.setPen(pen_twig)
        p.drawLine(QPointF(9.5 * s, 4.7 * s), QPointF(13.5 * s, 2.0 * s))
        p.drawLine(QPointF(10.5 * s, 4.6 * s), QPointF(14.0 * s, 7.5 * s))
        p.end()
        return pix, lw, lh

    def _render_snowball(self) -> Tuple[QPixmap, int]:
        half = 5
        dim = half * 2
        pix = self._make_pix(dim, dim)
        p = QPainter(pix)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        grad = QRadialGradient(half - 1, half - 1, 4.2)
        grad.setColorAt(0.0, QColor(255, 255, 255))
        grad.setColorAt(0.7, QColor(225, 238, 252))
        grad.setColorAt(1.0, QColor(195, 215, 240, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(grad)
        p.drawEllipse(0, 0, dim, dim)
        p.end()
        return pix, half


class GolemArtCache:
    """Caches GolemSpriteSet instances by (dpr, scale, scarf, head_scale, body_ratio)."""

    def __init__(self) -> None:
        self._cache: Dict[Tuple[float, float, int, float, float], GolemSpriteSet] = {}

    def get(
        self,
        dpr: float,
        scale: float,
        scarf_idx: int,
        head_scale: float = 1.0,
        body_ratio: float = 1.0,
    ) -> GolemSpriteSet:
        key = (
            round(max(1.0, dpr), 2),
            round(scale, 2),
            scarf_idx % len(SCARF_COLORS),
            round(head_scale, 2),
            round(body_ratio, 2),
        )
        s = self._cache.get(key)
        if s is None:
            s = GolemSpriteSet(key[0], key[1], key[2], key[3], key[4])
            self._cache[key] = s
        return s


def draw_golem(
    painter: QPainter,
    sprites: GolemSpriteSet,
    x: float,
    y: float,
    facing: int,
    tilt_deg: float,
    squash_x: float,
    squash_y: float,
    look_offset_x: float,
    blink_amount: float,
    wave_angle_deg: float,
    scarf_sway: float,
    scared: bool,
    bob_y: float,
) -> None:
    """Draw an animated golem whose feet rest at (x, y)."""
    s = sprites.scale

    # 1. Soft contact shadow on snow surface
    painter.drawPixmap(
        int(x - sprites.shadow_w * 0.5),
        int(y - sprites.shadow_h * 0.55),
        sprites.shadow_pix,
    )

    painter.save()
    painter.translate(x, y + bob_y)
    painter.rotate(tilt_deg)
    painter.scale(squash_x, squash_y)

    # 2. Back arm
    painter.save()
    painter.translate(-6.5 * s * facing, -26.0 * s)
    if facing > 0:
        painter.scale(-1.0, 1.0)
    painter.rotate(-14.0)
    painter.drawPixmap(0, int(-sprites.arm_h * 0.5), sprites.arm_pix)
    painter.restore()

    # 3. Body (two snowballs + scarf collar)
    painter.drawPixmap(
        int(-sprites.body_w * 0.5),
        int(-sprites.body_h),
        sprites.body_pix,
    )

    # 4. Fluttering scarf tail
    sc_main, sc_dark = SCARF_COLORS[sprites.scarf_idx]
    tail_dir = -facing
    tail_x = 3.0 * s * facing
    tail_y = -34.0 * s
    tail = QPolygonF(
        [
            QPointF(tail_x, tail_y),
            QPointF(tail_x + tail_dir * (9.0 * s + scarf_sway * 2.5), tail_y + 4.5 * s + scarf_sway * 1.5),
            QPointF(tail_x + tail_dir * (11.0 * s + scarf_sway * 3.0), tail_y + 9.0 * s + scarf_sway * 1.8),
            QPointF(tail_x + tail_dir * (5.5 * s + scarf_sway * 1.5), tail_y + 8.0 * s + scarf_sway),
        ]
    )
    painter.setPen(QPen(sc_dark, 0.8))
    painter.setBrush(sc_main)
    painter.drawPolygon(tail)

    # 5. Front arm (waves when cursor is near)
    painter.save()
    painter.translate(6.5 * s * facing, -26.0 * s)
    if facing < 0:
        painter.scale(-1.0, 1.0)
    painter.rotate(wave_angle_deg)
    painter.drawPixmap(0, int(-sprites.arm_h * 0.5), sprites.arm_pix)
    painter.restore()

    # 6. Carved pumpkin head
    hs = sprites.head_size
    head_y = -sprites.body_h - hs + 5.0 * s
    painter.drawPixmap(int(-hs * 0.5), int(head_y), sprites.head_pix)

    # Carved face (triangle eyes + jagged mouth), shifted subtly by look_offset_x
    face_cx = look_offset_x * 2.2 * s
    face_cy = head_y + hs * 0.54
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(48, 22, 6))

    eye_h = max(0.6, (1.0 - blink_amount) * (4.2 * s))
    for side in (-1.0, 1.0):
        ex = face_cx + side * 4.2 * s
        ey = face_cy - 2.0 * s
        if scared:
            painter.drawEllipse(QPointF(ex, ey), 2.1 * s, 2.4 * s)
        else:
            tri = QPolygonF(
                [
                    QPointF(ex, ey - eye_h * 0.5),
                    QPointF(ex - 2.0 * s, ey + eye_h * 0.5),
                    QPointF(ex + 2.0 * s, ey + eye_h * 0.5),
                ]
            )
            painter.drawPolygon(tri)

    # Jagged carved mouth
    mouth = QPainterPath()
    my = face_cy + 3.2 * s
    mouth.moveTo(face_cx - 5.0 * s, my)
    mouth.lineTo(face_cx - 2.5 * s, my + 2.0 * s)
    mouth.lineTo(face_cx, my + 0.3 * s)
    mouth.lineTo(face_cx + 2.5 * s, my + 2.0 * s)
    mouth.lineTo(face_cx + 5.0 * s, my)
    mouth.lineTo(face_cx + 3.5 * s, my + 3.4 * s)
    mouth.lineTo(face_cx - 3.5 * s, my + 3.4 * s)
    mouth.closeSubpath()
    painter.drawPath(mouth)

    # "!" indicator when scared
    if scared:
        painter.setPen(QColor(255, 80, 60))
        font = QFont("Segoe UI", int(round(10 * s)), QFont.Weight.Bold)
        painter.setFont(font)
        painter.drawText(QPointF(-3.0 * s, head_y - 3.0 * s), "!")

    painter.restore()

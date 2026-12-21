"""Pre-rendered vector QPixmap sprites and animated drawing for the Snowplow Truck."""

from __future__ import annotations

import math
from typing import Dict, Tuple

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
    QRadialGradient,
)


class SnowplowSpriteSet:
    """Pre-rendered static truck body, wheels, blade, and shadow scaled by DPR."""

    # Logical dimensions (~88 px long, ~50 px tall)
    BODY_W = 74
    BODY_H = 44
    WHEEL_R_REAR = 12
    WHEEL_R_FRONT = 9
    BLADE_W = 20
    BLADE_H = 26

    def __init__(self, dpr: float = 1.0) -> None:
        self.dpr = max(1.0, float(dpr))
        self.body_pix = self._render_body()
        self.wheel_rear_pix = self._render_wheel(self.WHEEL_R_REAR)
        self.wheel_front_pix = self._render_wheel(self.WHEEL_R_FRONT)
        self.blade_pix = self._render_blade()
        self.shadow_pix = self._render_shadow()
        self.chunk_pix = self._render_chunk()

    def _make_pix(self, lw: int, lh: int) -> QPixmap:
        pw = max(2, int(round(lw * self.dpr)))
        ph = max(2, int(round(lh * self.dpr)))
        pix = QPixmap(pw, ph)
        pix.fill(Qt.GlobalColor.transparent)
        pix.setDevicePixelRatio(self.dpr)
        return pix

    def _render_shadow(self) -> QPixmap:
        lw, lh = 86, 12
        pix = self._make_pix(lw, lh)
        p = QPainter(pix)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        grad = QRadialGradient(lw * 0.5, lh * 0.5, lw * 0.48)
        grad.setColorAt(0.0, QColor(30, 55, 90, 95))
        grad.setColorAt(0.7, QColor(35, 60, 95, 35))
        grad.setColorAt(1.0, QColor(35, 60, 95, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(grad)
        p.drawEllipse(QRectF(0, 0, lw, lh))
        p.end()
        return pix

    def _render_body(self) -> QPixmap:
        pix = self._make_pix(self.BODY_W, self.BODY_H)
        p = QPainter(pix)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        # Exhaust stack at rear
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(52, 62, 82))
        p.drawRoundedRect(QRectF(6, 10, 4, 14), 1.5, 1.5)

        # Dark navy chassis base
        p.setBrush(QColor(34, 46, 72))
        p.drawRoundedRect(QRectF(2, 31, 66, 7), 2.5, 2.5)

        # Chunky red body gradient (rear engine + cab + front hood)
        body_path = QPainterPath()
        body_path.moveTo(4, 33)
        body_path.lineTo(4, 17)
        body_path.lineTo(20, 14)
        body_path.lineTo(20, 5)
        body_path.lineTo(44, 5)
        body_path.lineTo(50, 17)
        body_path.lineTo(66, 19)
        body_path.lineTo(67, 33)
        body_path.closeSubpath()

        grad = QLinearGradient(0, 5, 0, 34)
        grad.setColorAt(0.0, QColor(246, 68, 76))
        grad.setColorAt(0.55, QColor(224, 42, 52))
        grad.setColorAt(1.0, QColor(172, 24, 34))
        p.setPen(QPen(QColor(140, 20, 28, 190), 1.0))
        p.setBrush(grad)
        p.drawPath(body_path)

        # Hood highlight
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 150, 155, 110))
        p.drawRoundedRect(QRectF(50, 19.5, 14, 2.2), 1.0, 1.0)

        # Dark cab windows with diagonal glass shine
        win_rear = QPolygonF(
            [QPointF(23, 8), QPointF(34, 8), QPointF(34, 19), QPointF(23, 19)]
        )
        win_front = QPolygonF(
            [QPointF(36, 8), QPointF(42.5, 8), QPointF(47.5, 19), QPointF(36, 19)]
        )
        p.setBrush(QColor(30, 44, 68))
        p.drawPolygon(win_rear)
        p.drawPolygon(win_front)

        # Diagonal glass reflection
        p.setBrush(QColor(180, 215, 245, 55))
        p.drawPolygon(
            QPolygonF([QPointF(25, 8.5), QPointF(29, 8.5), QPointF(25, 18.5), QPointF(23.5, 18.5)])
        )
        p.drawPolygon(
            QPolygonF([QPointF(37.5, 8.5), QPointF(40.5, 8.5), QPointF(38, 18.5), QPointF(36.5, 18.5)])
        )

        # Dark grille/vent slots on side & front hood
        p.setBrush(QColor(30, 40, 60))
        for vx in (14.5, 17.0, 56.0, 59.0, 62.0):
            p.drawRoundedRect(QRectF(vx, 21, 1.6, 7), 0.7, 0.7)

        # Yellow headlight at front
        p.setBrush(QColor(255, 224, 95))
        p.drawRoundedRect(QRectF(64.5, 24, 3.0, 4.2), 1.0, 1.0)

        # Small snow lump on cab roof & rear hood
        p.setBrush(QColor(246, 251, 255))
        p.drawEllipse(QRectF(27, 3.4, 11, 3.2))
        p.drawEllipse(QRectF(4.5, 15.2, 8.5, 2.8))

        p.end()
        return pix

    def _render_wheel(self, radius: int) -> QPixmap:
        dim = radius * 2 + 2
        pix = self._make_pix(dim, dim)
        p = QPainter(pix)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        cx = dim * 0.5
        cy = dim * 0.5

        # Outer dark tire
        p.setPen(QPen(QColor(22, 30, 46), 1.0))
        p.setBrush(QColor(36, 48, 72))
        p.drawEllipse(QPointF(cx, cy), radius, radius)

        # Red inner hub
        hub_r = radius * 0.56
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(225, 48, 58))
        p.drawEllipse(QPointF(cx, cy), hub_r, hub_r)

        # Rotating spokes so wheel spin is visible
        p.setPen(QPen(QColor(36, 48, 72), 1.4))
        for i in range(4):
            a = i * (math.pi / 2.0)
            p.drawLine(
                QPointF(cx, cy),
                QPointF(cx + math.cos(a) * hub_r, cy + math.sin(a) * hub_r),
            )
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(245, 200, 205))
        p.drawEllipse(QPointF(cx, cy), 1.8, 1.8)
        p.end()
        return pix

    def _render_blade(self) -> QPixmap:
        pix = self._make_pix(self.BLADE_W, self.BLADE_H)
        p = QPainter(pix)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        # Curved red plow blade
        blade = QPainterPath()
        blade.moveTo(4, 3)
        blade.quadTo(16, 8, 14, 23)
        blade.lineTo(8, 24)
        blade.quadTo(9, 11, 2, 5)
        blade.closeSubpath()

        p.setPen(QPen(QColor(150, 24, 32), 1.0))
        p.setBrush(QColor(228, 44, 54))
        p.drawPath(blade)

        # White/light scraping edge at bottom-front
        p.setPen(QPen(QColor(242, 247, 255), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(14, 21), QPointF(9, 24))
        p.end()
        return pix

    def _render_chunk(self) -> QPixmap:
        dim = 10
        pix = self._make_pix(dim, dim)
        p = QPainter(pix)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        grad = QRadialGradient(4.0, 4.0, 4.5)
        grad.setColorAt(0.0, QColor(255, 255, 255))
        grad.setColorAt(0.7, QColor(226, 238, 252))
        grad.setColorAt(1.0, QColor(200, 218, 242, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(grad)
        p.drawEllipse(1, 1, 8, 8)
        p.end()
        return pix


class SnowplowArtCache:
    """Caches SnowplowSpriteSet instances by DPR."""

    def __init__(self) -> None:
        self._cache: Dict[float, SnowplowSpriteSet] = {}

    def get(self, dpr: float) -> SnowplowSpriteSet:
        key = round(max(1.0, float(dpr)), 2)
        s = self._cache.get(key)
        if s is None:
            s = SnowplowSpriteSet(key)
            self._cache[key] = s
        return s


def draw_berm(
    painter: QPainter,
    blade_front_x: float,
    ledge_y: float,
    berm_height: float,
    berm_width: float,
    wobble_t: float,
) -> None:
    """Draw the rounded snow wave pushed ahead of the blade."""
    if berm_height < 0.8 or berm_width < 4.0:
        return

    base_y = ledge_y + 1.5
    x0 = blade_front_x - 3.0
    x1 = blade_front_x + berm_width
    wobble = math.sin(wobble_t * 11.0) * min(1.5, berm_height * 0.08)

    path = QPainterPath()
    path.moveTo(x0, base_y)
    path.lineTo(x0, ledge_y - berm_height * 0.82)
    path.cubicTo(
        x0 + berm_width * 0.25,
        ledge_y - berm_height * 1.08 + wobble,
        x0 + berm_width * 0.68,
        ledge_y - berm_height * 0.65 - wobble,
        x1,
        base_y,
    )
    path.closeSubpath()

    grad = QLinearGradient(0, ledge_y - berm_height, 0, base_y)
    grad.setColorAt(0.0, QColor(255, 255, 255, 246))
    grad.setColorAt(0.6, QColor(238, 245, 253, 240))
    grad.setColorAt(1.0, QColor(218, 230, 246, 235))

    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(grad)
    painter.drawPath(path)

    # Soft top highlight
    top_hl = QPainterPath()
    top_hl.moveTo(x0 + 1.0, ledge_y - berm_height * 0.82)
    top_hl.cubicTo(
        x0 + berm_width * 0.25,
        ledge_y - berm_height * 1.08 + wobble,
        x0 + berm_width * 0.68,
        ledge_y - berm_height * 0.65 - wobble,
        x1 - 1.0,
        base_y - 0.5,
    )
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setPen(QPen(QColor(255, 255, 255, 200), 1.3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    painter.drawPath(top_hl)


def draw_snowplow(
    painter: QPainter,
    sprites: SnowplowSpriteSet,
    x: float,
    y: float,
    wheel_angle_deg: float,
    bounce_y: float,
    squash_x: float,
    squash_y: float,
    blade_raise_px: float,
    blade_tilt_deg: float,
    beacon_phase: float,
    opacity: float = 1.0,
) -> None:
    """Draw the animated snowplow truck with rear-to-front baseline at (x, y)."""
    if opacity <= 0.01:
        return

    painter.save()
    painter.setOpacity(opacity)

    # Contact shadow
    painter.drawPixmap(int(x - 4.0), int(y - 6.0), sprites.shadow_pix)

    painter.translate(x, y + bounce_y)
    painter.scale(squash_x, squash_y)

    # Headlight beam cone (subtle)
    beam = QPolygonF([QPointF(66, -15), QPointF(94, -22), QPointF(94, -5), QPointF(66, -11)])
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(255, 240, 155, 36))
    painter.drawPolygon(beam)

    # Static truck body (bottom sits ~6 px above ground for wheels)
    painter.drawPixmap(0, -sprites.BODY_H - 6, sprites.body_pix)

    # Alternating amber roof beacons with faint glow
    left_on = math.sin(beacon_phase) >= 0.0
    for bx, active in ((25.0, left_on), (37.0, not left_on)):
        by = -sprites.BODY_H - 6 + 3.0
        if active:
            painter.setBrush(QColor(255, 190, 40, 55))
            painter.drawEllipse(QPointF(bx, by), 7.5, 7.5)
            painter.setBrush(QColor(255, 200, 50))
        else:
            painter.setBrush(QColor(175, 105, 30))
        painter.drawRoundedRect(QRectF(bx - 2.0, by - 3.0, 4.0, 3.6), 1.4, 1.4)

    # Blade mounting arms + front angled blade
    arm_y0 = -20.0
    blade_x = 67.0
    blade_y = -24.0 - blade_raise_px
    painter.setPen(QPen(QColor(218, 48, 58), 3.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    painter.drawLine(QPointF(46.0, arm_y0), QPointF(blade_x + 4.0, blade_y + 13.0))

    painter.save()
    painter.translate(blade_x + 8.0, blade_y + 12.0)
    painter.rotate(blade_tilt_deg)
    painter.drawPixmap(-8, -12, sprites.blade_pix)
    painter.restore()

    # Rotating rear & front wheels
    for wx, wr, wpix in (
        (18.0, sprites.WHEEL_R_REAR, sprites.wheel_rear_pix),
        (52.0, sprites.WHEEL_R_FRONT, sprites.wheel_front_pix),
    ):
        painter.save()
        painter.translate(wx, -wr)
        painter.rotate(wheel_angle_deg)
        half = wpix.width() / (2.0 * sprites.dpr)
        painter.drawPixmap(int(-half), int(-half), wpix)
        painter.restore()

    painter.restore()
    painter.setOpacity(1.0)

"""Transparent, click-through, always-on-top per-monitor overlay window."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
import sys
import time
from typing import TYPE_CHECKING, Callable, Optional, Set, Tuple

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QScreen
from PySide6.QtWidgets import QWidget

from .effects import EffectSpriteBank, EffectSystem, SantaSleigh
from .golem import GolemManager
from .height_map import HeightMapManager
from .logging_setup import SubsystemGuard
from .snow_system import FlakeSpriteBank, SnowIntensity, SnowSystem
from .snowman_builder import SnowmanBuilder
from .window_tracker import WindowTracker, get_monitor_physical_rects

if TYPE_CHECKING:
    from .snowplow import SnowplowCoordinator

# Win32 extended window style constants
GWL_EXSTYLE = -20
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_TOPMOST = 0x00000008
WS_EX_APPWINDOW = 0x00040000
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000

HWND_TOPMOST = wintypes.HWND(-1)
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020

if sys.platform == "win32":
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _LONG_PTR = ctypes.c_ssize_t

    _GetWindowLongPtrW = _user32.GetWindowLongPtrW
    _GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
    _GetWindowLongPtrW.restype = _LONG_PTR

    _SetWindowLongPtrW = _user32.SetWindowLongPtrW
    _SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, _LONG_PTR]
    _SetWindowLongPtrW.restype = _LONG_PTR

    _SetWindowPos = _user32.SetWindowPos
    _SetWindowPos.argtypes = [
        wintypes.HWND,
        wintypes.HWND,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_uint,
    ]
    _SetWindowPos.restype = wintypes.BOOL

    _GetCursorPos = _user32.GetCursorPos
    _GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    _GetCursorPos.restype = wintypes.BOOL

    _SetWindowDisplayAffinity = _user32.SetWindowDisplayAffinity
    _SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
    _SetWindowDisplayAffinity.restype = wintypes.BOOL
else:
    _GetCursorPos = None
    _SetWindowDisplayAffinity = None

WDA_NONE = 0x00000000
WDA_EXCLUDEFROMCAPTURE = 0x00000011


def apply_win32_overlay_styles(hwnd_int: int) -> None:
    """Apply WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE."""
    if sys.platform != "win32" or not hwnd_int:
        return

    hwnd = wintypes.HWND(hwnd_int)
    ex_style = _GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
    new_style = (
        ex_style
        | WS_EX_LAYERED
        | WS_EX_TRANSPARENT
        | WS_EX_TOOLWINDOW
        | WS_EX_NOACTIVATE
    ) & ~WS_EX_APPWINDOW

    if new_style != ex_style:
        _SetWindowLongPtrW(hwnd, GWL_EXSTYLE, new_style)

    _SetWindowPos(
        hwnd,
        HWND_TOPMOST,
        0,
        0,
        0,
        0,
        SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_FRAMECHANGED,
    )


def verify_win32_overlay_styles(hwnd_int: int) -> bool:
    if sys.platform != "win32" or not hwnd_int:
        return True
    ex = _GetWindowLongPtrW(wintypes.HWND(hwnd_int), GWL_EXSTYLE)
    req = WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
    return bool((ex & req) == req and not (ex & WS_EX_APPWINDOW))


def set_win32_click_through(hwnd_int: int, click_through: bool) -> None:
    """Toggle WS_EX_TRANSPARENT without stealing focus or recreating the HWND."""
    if sys.platform != "win32" or not hwnd_int:
        return
    hwnd = wintypes.HWND(hwnd_int)
    ex = _GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
    new_ex = (ex | WS_EX_TRANSPARENT) if click_through else (ex & ~WS_EX_TRANSPARENT)
    if new_ex != ex:
        _SetWindowLongPtrW(hwnd, GWL_EXSTYLE, new_ex)


class OverlayWindow(QWidget):
    """Frameless, transparent, click-through overlay bound to a single QScreen."""

    TARGET_INTERVAL_MS = 16  # ~60 FPS
    TRACK_INTERVAL_MS = 100  # ~10 Hz window enumeration
    MAX_DT_SEC = 0.05

    _shared_tracker = WindowTracker()
    _shared_own_hwnds: Set[int] = set()
    _last_poll_time: float = 0.0
    _last_fast_time: float = 0.0
    _last_cursor_time: float = 0.0
    _shared_cursor_phys: Tuple[int, int] = (0, 0)

    def __init__(
        self,
        screen: QScreen,
        sprite_bank: FlakeSpriteBank,
        intensity: SnowIntensity = SnowIntensity.MEDIUM,
        paused: bool = False,
        debug_surfaces: bool = False,
        debug_perf: bool = False,
        snowplow: Optional["SnowplowCoordinator"] = None,
        on_frame_tick: Optional[Callable[[float], None]] = None,
        guard: Optional[SubsystemGuard] = None,
    ) -> None:
        super().__init__(None)
        self._screen = screen
        self._paused = paused
        self._user_paused = paused
        self._fullscreen_paused = False
        self._session_paused = False
        self._pause_in_fullscreen = True
        self._debug_surfaces = debug_surfaces
        self._debug_perf = debug_perf
        self._snowplow = snowplow
        self._on_frame_tick = on_frame_tick
        self._guard = guard
        self._melt_enabled = True
        self._last_tick = time.perf_counter()
        self._own_hwnd: int = 0
        self._seen_epoch: int = -1
        self._last_debug_log: float = 0.0
        self._perf_wall0: float = time.perf_counter()
        self._perf_cpu0: float = time.process_time()
        self._perf_frames: int = 0
        self._fps_display: float = 60.0
        self._cpu_display: float = 0.0

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        geo = screen.geometry()
        self.setGeometry(geo)
        self._phys_rect: Tuple[int, int, int, int] = self._resolve_phys_rect()

        self._height_map = HeightMapManager()
        self._effect_bank = EffectSpriteBank(dpr=screen.devicePixelRatio())
        self._effects = EffectSystem(self._effect_bank)
        self._sleigh = SantaSleigh()
        self._fade_alpha: float = 0.0
        self._fading_out: bool = False
        self._golems = GolemManager(dpr=screen.devicePixelRatio())
        self._builder = SnowmanBuilder()
        self._is_click_through: bool = True
        self._melt_hover_time: float = 0.0
        self._last_move_time: float = time.perf_counter()
        self._last_local_cx: float = -9999.0
        self._last_local_cy: float = -9999.0
        self._snow = SnowSystem(
            width=geo.width(),
            height=geo.height(),
            sprite_bank=sprite_bank,
            intensity=intensity,
            height_map=self._height_map,
            effects=self._effects,
        )

        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.setInterval(self.TARGET_INTERVAL_MS)
        self._timer.timeout.connect(self._on_tick)

        self._track_timer = QTimer(self)
        self._track_timer.setInterval(self.TRACK_INTERVAL_MS)
        self._track_timer.timeout.connect(self._on_track_windows)

        screen.geometryChanged.connect(self._on_screen_geometry_changed)

    def _resolve_phys_rect(self) -> Tuple[int, int, int, int]:
        phys_map = get_monitor_physical_rects()
        name = self._screen.name()
        if name in phys_map:
            return phys_map[name]
        geo = self._screen.geometry()
        dpr = self._screen.devicePixelRatio()
        return (
            int(round(geo.x() * dpr)),
            int(round(geo.y() * dpr)),
            int(round((geo.x() + geo.width()) * dpr)),
            int(round((geo.y() + geo.height()) * dpr)),
        )

    def start(self) -> None:
        """Show the overlay without activating it, apply Win32 styles, and start loops."""
        try:
            self.setWindowOpacity(0.0)
            self.show()
            self._own_hwnd = int(self.winId())
            apply_win32_overlay_styles(self._own_hwnd)
            if self._own_hwnd:
                OverlayWindow._shared_own_hwnds.add(self._own_hwnd)
                OverlayWindow._shared_tracker.set_own_hwnds(OverlayWindow._shared_own_hwnds)

            self._last_tick = time.perf_counter()
            self._on_track_windows()
            if not self._paused:
                self._timer.start()
                self._track_timer.start()
        except Exception as exc:
            # Never leave a click-blocking window behind on failure
            self._timer.stop()
            self._track_timer.stop()
            self.hide()
            self.close()
            if self._guard is not None:
                self._guard.record_error("overlay", exc)

    def _sync_pause_state(self) -> None:
        should_pause = self._user_paused or self._fullscreen_paused or self._session_paused
        if should_pause == self._paused:
            return
        self._paused = should_pause
        if should_pause:
            if not self._is_click_through:
                self._set_click_through(True)
            if self._builder.is_holding:
                self._builder.on_mouse_release(Qt.MouseButton.LeftButton)
                self.releaseMouse()
            self._timer.stop()
            if self._fullscreen_paused and not (self._user_paused or self._session_paused):
                self.hide()
                self._track_timer.setInterval(250)
            else:
                self._track_timer.stop()
        else:
            self._track_timer.setInterval(self.TRACK_INTERVAL_MS)
            if not self.isVisible():
                self.setWindowOpacity(0.0)
                self.show()
                apply_win32_overlay_styles(int(self.winId()))
                self.set_hide_from_screenshots(getattr(self, "_hide_from_screenshots", False))
            self._last_tick = time.perf_counter()
            self._on_track_windows()
            self._timer.start()
            self._track_timer.start()

    def set_paused(self, paused: bool) -> None:
        self._user_paused = bool(paused)
        self._sync_pause_state()

    def set_session_paused(self, paused: bool) -> None:
        self._session_paused = bool(paused)
        self._sync_pause_state()

    def set_pause_in_fullscreen(self, enabled: bool) -> None:
        self._pause_in_fullscreen = bool(enabled)
        if not self._pause_in_fullscreen and self._fullscreen_paused:
            self._fullscreen_paused = False
            self._sync_pause_state()

    def set_intensity(self, intensity: SnowIntensity) -> None:
        self._snow.set_intensity(intensity)
        if self._paused:
            self.update()

    def set_melt_enabled(self, enabled: bool) -> None:
        self._melt_enabled = bool(enabled)
        if not self._melt_enabled:
            self._effects.set_glow(False, 0.0, 0.0, 1.0)

    def set_golem_config(self, count: int, enabled: bool) -> None:
        self._golems.set_config(count, enabled)
        if self._paused:
            self.update()

    def set_sleigh_enabled(self, enabled: bool) -> None:
        self._sleigh.enabled = bool(enabled)

    def set_hide_from_screenshots(self, enabled: bool) -> None:
        self._hide_from_screenshots = bool(enabled)
        if _SetWindowDisplayAffinity is not None and self._own_hwnd:
            affinity = WDA_EXCLUDEFROMCAPTURE if self._hide_from_screenshots else WDA_NONE
            _SetWindowDisplayAffinity(wintypes.HWND(self._own_hwnd), affinity)

    def start_fade_out(self) -> None:
        self._fading_out = True

    def set_build_snowmen(self, enabled: bool) -> None:
        self._builder.enabled = bool(enabled)
        if not self._builder.enabled and not self._is_click_through:
            self._set_click_through(True)

    def _set_click_through(self, click_through: bool) -> None:
        if self._is_click_through == click_through:
            return
        self._is_click_through = click_through
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, click_through)
        set_win32_click_through(self._own_hwnd, click_through)

    def clear_all_snow(self) -> None:
        self._height_map.clear_all_snow(self._effects)
        self._builder.clear_all(self._effects)
        self.update()

    def update_sprite_bank(self, sprite_bank: FlakeSpriteBank) -> None:
        geo = self._screen.geometry()
        self._phys_rect = self._resolve_phys_rect()
        self._effect_bank = EffectSpriteBank(dpr=self._screen.devicePixelRatio())
        self._effects.set_sprite_bank(self._effect_bank)
        self._golems.set_dpr(self._screen.devicePixelRatio())
        self._snow.resize(geo.width(), geo.height(), sprite_bank=sprite_bank)

    def _on_screen_geometry_changed(self, geo) -> None:
        self.setGeometry(geo)
        self._phys_rect = self._resolve_phys_rect()
        self._snow.resize(geo.width(), geo.height())

    def _sync_surfaces_from_tracker(self) -> None:
        pl, pt, pr, pb = self._phys_rect
        if self._pause_in_fullscreen:
            is_fs = OverlayWindow._shared_tracker.is_monitor_fullscreen(pl, pt, pr, pb)
            if is_fs != self._fullscreen_paused:
                self._fullscreen_paused = is_fs
                self._sync_pause_state()
                if self._fullscreen_paused:
                    return

        dpr = self._screen.devicePixelRatio()
        surfaces = OverlayWindow._shared_tracker.get_surfaces_for_monitor(
            pl, pt, pr, pb, dpr
        )
        self._height_map.sync_surfaces(
            surfaces, OverlayWindow._shared_tracker.open_hwnds
        )
        self._seen_epoch = OverlayWindow._shared_tracker.epoch

    def _on_track_windows(self) -> None:
        now = time.perf_counter()
        if now - OverlayWindow._last_poll_time >= 0.08:
            OverlayWindow._shared_tracker.poll()
            OverlayWindow._last_poll_time = now
            OverlayWindow._last_fast_time = now

        self._sync_surfaces_from_tracker()

    def _on_tick(self) -> None:
        now = time.perf_counter()
        dt = min(self.MAX_DT_SEC, max(0.0, now - self._last_tick))
        self._last_tick = now

        if now - OverlayWindow._last_fast_time >= 0.010:
            try:
                OverlayWindow._shared_tracker.fast_refresh()
            except Exception as exc:
                if self._guard is not None:
                    self._guard.record_error("window_tracker", exc)
            OverlayWindow._last_fast_time = now

        if self._seen_epoch != OverlayWindow._shared_tracker.epoch:
            try:
                self._sync_surfaces_from_tracker()
            except Exception as exc:
                if self._guard is not None:
                    self._guard.record_error("height_map", exc)

        if _GetCursorPos is not None and now - OverlayWindow._last_cursor_time >= 0.010:
            pt = wintypes.POINT()
            if _GetCursorPos(ctypes.byref(pt)):
                OverlayWindow._shared_cursor_phys = (int(pt.x), int(pt.y))
            OverlayWindow._last_cursor_time = now

        cx_phys, cy_phys = OverlayWindow._shared_cursor_phys
        pl, mon_top, pr, pb = self._phys_rect
        dpr = max(1.0, self._screen.devicePixelRatio())
        local_cx = (cx_phys - pl) / dpr
        local_cy = (cy_phys - mon_top) / dpr
        self._last_local_cx = local_cx
        self._last_local_cy = local_cy
        w_log = (pr - pl) / dpr
        h_log = (pb - mon_top) / dpr
        in_bounds = -40.0 <= local_cx <= w_log + 40.0 and -40.0 <= local_cy <= h_log + 40.0

        # Toggle click-through dynamically: interactive only over piles, snowballs, or snowmen
        want_interactive = in_bounds and self._builder.hit_test_interactive(
            local_cx, local_cy, self._height_map
        )
        self._set_click_through(not want_interactive)

        # Hover-to-melt: start only after ~0.6 s on a loose pile, never while holding
        if self._melt_enabled and in_bounds and not self._builder.is_holding:
            over_loose_pile = any(
                s.left <= local_cx <= s.right
                and (p := self._height_map._piles.get(s.hwnd)) is not None
                and p.has_snow
                and p.is_x_visible(local_cx)
                and (s.top_y - p.height_at(local_cx) - 40.0 <= local_cy <= s.top_y + 40.0)
                for s in self._height_map._draw_surfaces
            )
            if over_loose_pile:
                self._melt_hover_time += dt
            else:
                self._melt_hover_time = 0.0

            if self._melt_hover_time >= 0.60:
                try:
                    melted_pile = self._height_map.apply_hover_melt(
                        local_cx, local_cy, dt, self._effects
                    )
                    melted_berm = (
                        self._snowplow.melt_berm_at(self, local_cx, local_cy, dt)
                        if self._snowplow is not None
                        else False
                    )
                    if (melted_pile or melted_berm) and self._snowplow is not None:
                        self._snowplow.reset_idle_timer()
                except Exception as exc:
                    if self._guard is not None:
                        self._guard.record_error("height_map", exc)
            else:
                self._effects.set_glow(False, local_cx, local_cy, dt)
        else:
            self._melt_hover_time = 0.0
            self._effects.set_glow(False, local_cx, local_cy, dt)

        try:
            self._builder.update(
                dt,
                self._height_map.surfaces,
                self._height_map,
                self._effects,
                w_log,
                h_log,
            )
        except Exception as exc:
            if self._guard is not None:
                self._guard.record_error("snowman_builder", exc)

        if self._on_frame_tick is not None and (self._guard is None or self._guard.is_enabled("snowplow")):
            try:
                self._on_frame_tick(dt)
            except Exception as exc:
                if self._guard is not None:
                    self._guard.record_error("snowplow", exc)

        if self._guard is None or self._guard.is_enabled("golems"):
            try:
                self._golems.update(
                    dt,
                    self._height_map.surfaces,
                    self._height_map,
                    self._effects,
                    local_cx,
                    local_cy,
                    w_log,
                    h_log,
                )
            except Exception as exc:
                if self._guard is not None:
                    self._guard.record_error("golems", exc)

        if self._fading_out:
            self._fade_alpha = max(0.0, self._fade_alpha - dt * 3.0)
            self.setWindowOpacity(self._fade_alpha)
        elif self._fade_alpha < 1.0:
            self._fade_alpha = min(1.0, self._fade_alpha + dt * 2.0)
            self.setWindowOpacity(self._fade_alpha)

        try:
            self._sleigh.update(dt, w_log)
            self._snow.update(dt)
        except Exception as exc:
            if self._guard is not None:
                self._guard.record_error("snow_system", exc)

        if self._debug_perf:
            self._perf_frames += 1
            wall_elapsed = now - self._perf_wall0
            if wall_elapsed >= 1.0:
                cpu_elapsed = time.process_time() - self._perf_cpu0
                cores = os.cpu_count() or 1
                self._fps_display = self._perf_frames / wall_elapsed
                self._cpu_display = 100.0 * cpu_elapsed / (wall_elapsed * cores)
                self._perf_wall0 = now
                self._perf_cpu0 = time.process_time()
                self._perf_frames = 0
                print(
                    f"[PERF {self._screen.name()}] FPS={self._fps_display:.1f} CPU={self._cpu_display:.2f}%",
                    flush=True,
                )
        if self._debug_surfaces and now - self._last_debug_log >= 1.0:
            self._last_debug_log = now
            self._log_debug_surfaces()
        self.update()

    def _log_debug_surfaces(self) -> None:
        surfs = self._height_map.surfaces
        print(
            f"[DEBUG {self._screen.name()}] surfaces={len(surfs)} hits={self._height_map.hit_count}",
            flush=True,
        )
        for s in surfs:
            pile = self._height_map._piles.get(s.hwnd)
            max_h = float(pile.heights.max()) if pile is not None and pile.has_snow else 0.0
            print(
                f"  hwnd={s.hwnd} title={s.title!r} bounds=({s.left:.1f},{s.top_y:.1f},{s.right:.1f}) "
                f"vis_segs={len(s.visible_segments)} max_h={max_h:.2f}",
                flush=True,
            )

    def _draw_debug_surfaces(self, painter: QPainter) -> None:
        red_pen = QPen(QColor(255, 60, 60, 220), 2.0)
        green_pen = QPen(QColor(60, 255, 90, 240), 3.0)
        text_pen = QPen(QColor(255, 255, 140, 240), 1.0)
        for s in self._height_map.surfaces:
            # Draw full top edge in red (covered parts)
            painter.setPen(red_pen)
            painter.drawLine(int(s.left), int(s.top_y), int(s.right), int(s.top_y))
            # Draw visible segments in green
            painter.setPen(green_pen)
            for seg_l, seg_r in s.visible_segments:
                painter.drawLine(int(seg_l), int(s.top_y), int(seg_r), int(s.top_y))
            # Label with title + HWND
            painter.setPen(text_pen)
            label = f"{s.title[:28]} ({s.hwnd})"
            painter.drawText(int(max(4.0, s.left + 4.0)), int(max(14.0, s.top_y - 4.0)), label)

    def _draw_debug_perf(self, painter: QPainter) -> None:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(15, 22, 34, 175))
        box_h = 46.0 if self._snowplow is not None else 28.0
        painter.drawRoundedRect(QRectF(12.0, 12.0, 225.0, box_h), 6.0, 6.0)
        painter.setPen(QColor(130, 245, 165))
        painter.setFont(QFont("Consolas", 10, QFont.Weight.Bold))
        painter.drawText(
            QRectF(18.0, 14.0, 215.0, 22.0),
            Qt.AlignmentFlag.AlignVCenter,
            f"FPS: {self._fps_display:.1f} | CPU: {self._cpu_display:.2f}%",
        )
        if self._snowplow is not None:
            painter.setPen(QColor(255, 210, 130))
            painter.drawText(
                QRectF(18.0, 34.0, 215.0, 22.0),
                Qt.AlignmentFlag.AlignVCenter,
                f"Plow: {self._snowplow.state} | Idle: {self._snowplow.idle_timer:.1f}s",
            )

    def mousePressEvent(self, event) -> None:  # noqa: N802
        pos = event.position()
        handled = self._builder.on_mouse_press(
            event.button(), pos.x(), pos.y(), self._height_map, self._effects
        )
        if handled and event.button() == Qt.MouseButton.LeftButton:
            self._melt_hover_time = 0.0
            self._last_move_time = time.perf_counter()
            self.grabMouse()
            event.accept()
        elif handled:
            event.accept()
        else:
            event.ignore()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._builder.is_holding:
            now = time.perf_counter()
            dt = max(0.008, min(0.05, now - self._last_move_time))
            self._last_move_time = now
            pos = event.position()
            self._builder.on_mouse_move(pos.x(), pos.y(), dt, self._height_map)
            event.accept()
        else:
            event.ignore()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._builder.is_holding:
            self._builder.on_mouse_release(event.button())
            self.releaseMouse()
            event.accept()
        else:
            event.ignore()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        try:
            if not self._is_click_through:
                # Invisible alpha=1 hit-pad so UpdateLayeredWindow delivers clicks over thin piles
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(255, 255, 255, 1))
                painter.drawRect(
                    int(self._last_local_cx) - 20,
                    int(self._last_local_cy) - 20,
                    40,
                    40,
                )
            self._snow.draw(painter)
            self._builder.draw(painter)
            if self._guard is None or self._guard.is_enabled("golems"):
                self._golems.draw(painter)
            if self._snowplow is not None and (self._guard is None or self._guard.is_enabled("snowplow")):
                self._snowplow.draw_for_overlay(
                    painter, self, self._screen.devicePixelRatio()
                )
            self._sleigh.draw(painter)
            if self._debug_surfaces:
                self._draw_debug_surfaces(painter)
            if self._debug_perf:
                self._draw_debug_perf(painter)
        except Exception as exc:
            if self._guard is not None:
                self._guard.record_error("paint", exc)
        finally:
            if painter.isActive():
                painter.end()

    def closeEvent(self, event) -> None:  # noqa: N802
        self._timer.stop()
        self._track_timer.stop()
        if self._own_hwnd and self._own_hwnd in OverlayWindow._shared_own_hwnds:
            OverlayWindow._shared_own_hwnds.discard(self._own_hwnd)
            OverlayWindow._shared_tracker.set_own_hwnds(OverlayWindow._shared_own_hwnds)
        super().closeEvent(event)

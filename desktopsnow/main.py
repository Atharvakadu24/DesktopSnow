"""Entry point, single-instance lock, Windows system event handling, and coordinator."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import sys
from typing import Dict, List

from PySide6.QtCore import QAbstractNativeEventFilter, QDir, QLockFile, QTimer, qVersion
from PySide6.QtGui import QScreen
from PySide6.QtWidgets import QApplication, QWidget

from .logging_setup import SubsystemGuard, setup_logging
from .overlay_window import OverlayWindow
from .settings import AppSettings, load_settings, save_settings, set_autostart
from .snow_system import FlakeSpriteBank, SnowIntensity
from .snowman_builder import SnowmanBuilder
from .snowplow import SnowplowCoordinator
from .tray import TrayController

_INTENSITY_MAP: Dict[str, SnowIntensity] = {
    "light": SnowIntensity.LIGHT,
    "medium": SnowIntensity.MEDIUM,
    "heavy": SnowIntensity.HEAVY,
}

WM_DISPLAYCHANGE = 0x007E
WM_POWERBROADCAST = 0x0218
PBT_APMSUSPEND = 0x0004
PBT_APMRESUMESUSPEND = 0x0007
PBT_APMRESUMEAUTOMATIC = 0x0012
WM_WTSSESSION_CHANGE = 0x02B1
WTS_SESSION_LOCK = 0x7
WTS_SESSION_UNLOCK = 0x8
WM_HOTKEY = 0x0312
HOTKEY_QUIT_ID = 1
HOTKEY_PAUSE_ID = 2
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
VK_P = 0x50
VK_Q = 0x51

if sys.platform == "win32":
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _RegisterWindowMessageW = _user32.RegisterWindowMessageW
    _RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
    _RegisterWindowMessageW.restype = wintypes.UINT
    _TASKBAR_CREATED_MSG = _RegisterWindowMessageW("TaskbarCreated")

    _RegisterHotKey = _user32.RegisterHotKey
    _RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
    _RegisterHotKey.restype = wintypes.BOOL
    _UnregisterHotKey = _user32.UnregisterHotKey
    _UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
    _UnregisterHotKey.restype = wintypes.BOOL

    _wtsapi32 = ctypes.WinDLL("wtsapi32", use_last_error=True)
    _WTSRegisterSessionNotification = _wtsapi32.WTSRegisterSessionNotification
    _WTSRegisterSessionNotification.argtypes = [wintypes.HWND, wintypes.DWORD]
    _WTSRegisterSessionNotification.restype = wintypes.BOOL
    _WTSUnRegisterSessionNotification = _wtsapi32.WTSUnRegisterSessionNotification
    _WTSUnRegisterSessionNotification.argtypes = [wintypes.HWND]
    _WTSUnRegisterSessionNotification.restype = wintypes.BOOL
else:
    _TASKBAR_CREATED_MSG = 0


class _WinEventFilter(QAbstractNativeEventFilter):
    """Handles Explorer TaskbarCreated, display changes, sleep/wake, and lock/unlock."""

    def __init__(self, controller: "DesktopSnowApp") -> None:
        super().__init__()
        self._ctrl = controller

    def nativeEventFilter(self, event_type, message):  # noqa: N802
        if sys.platform != "win32":
            return False, 0
        try:
            msg = wintypes.MSG.from_address(int(message))
            m = msg.message
            if _TASKBAR_CREATED_MSG and m == _TASKBAR_CREATED_MSG:
                self._ctrl._on_taskbar_recreated()
            elif m == WM_DISPLAYCHANGE:
                self._ctrl._rebuild_overlays()
            elif m == WM_POWERBROADCAST:
                if msg.wParam == PBT_APMSUSPEND:
                    self._ctrl._set_session_paused(True)
                elif msg.wParam in (PBT_APMRESUMESUSPEND, PBT_APMRESUMEAUTOMATIC):
                    self._ctrl._set_session_paused(False)
            elif m == WM_HOTKEY:
                if msg.wParam == HOTKEY_QUIT_ID:
                    self._ctrl._quit()
                elif msg.wParam == HOTKEY_PAUSE_ID:
                    self._ctrl._toggle_pause_hotkey()
            elif m == WM_WTSSESSION_CHANGE:
                if msg.wParam == WTS_SESSION_LOCK:
                    self._ctrl._set_session_paused(True)
                elif msg.wParam == WTS_SESSION_UNLOCK:
                    self._ctrl._set_session_paused(False)
        except Exception:
            pass
        return False, 0


class DesktopSnowApp:
    """Coordinates per-monitor overlays, display hot-plugging, settings, and tray."""

    def __init__(
        self,
        app: QApplication,
        debug_surfaces: bool = False,
        debug_perf: bool = False,
        debug_plow: bool = False,
    ) -> None:
        self._app = app
        self._debug_surfaces = debug_surfaces
        self._debug_perf = debug_perf
        self._logger = setup_logging()
        self._guard = SubsystemGuard(self._logger)
        self._settings = load_settings()
        self._last_autostart = self._settings.start_with_windows
        self._sprite_banks: Dict[float, FlakeSpriteBank] = {}
        self._overlays: List[OverlayWindow] = []
        self._builder = SnowmanBuilder()
        self._builder.enabled = self._settings.build_snowmen
        self._snowplow = SnowplowCoordinator()
        self._snowplow.enabled = self._settings.plow_enabled
        if debug_plow:
            self._snowplow.enable_debug_mode()
        self._last_plow_tick_time: float = 0.0

        # Hidden listener window for WTS session lock/unlock notifications
        self._msg_hwnd = 0
        self._msg_widget = QWidget()
        self._msg_widget.setWindowTitle("DesktopSnowMsg")
        if sys.platform == "win32":
            self._msg_hwnd = int(self._msg_widget.winId())
            try:
                _WTSRegisterSessionNotification(wintypes.HWND(self._msg_hwnd), 0)
            except Exception as exc:
                self._logger.warning("WTSRegisterSessionNotification failed: %s", exc)
            mods = MOD_CONTROL | MOD_ALT | MOD_SHIFT
            if not _RegisterHotKey(wintypes.HWND(self._msg_hwnd), HOTKEY_QUIT_ID, mods, VK_Q):
                self._logger.warning("Failed to register global hotkey Ctrl+Alt+Shift+Q")
            if not _RegisterHotKey(wintypes.HWND(self._msg_hwnd), HOTKEY_PAUSE_ID, mods, VK_P):
                self._logger.warning("Failed to register global hotkey Ctrl+Alt+Shift+P")

        self._logger.info(
            "DesktopSnow starting: Python=%s Qt=%s",
            sys.version.split()[0],
            qVersion(),
        )
        for idx, scr in enumerate(app.screens()):
            g = scr.geometry()
            self._logger.info(
                "Monitor %d: name=%s geom=(%d,%d,%dx%d) dpr=%.2f",
                idx,
                scr.name(),
                g.x(),
                g.y(),
                g.width(),
                g.height(),
                scr.devicePixelRatio(),
            )

        self._event_filter = _WinEventFilter(self)
        app.installNativeEventFilter(self._event_filter)

        self._tray = TrayController(
            app=app,
            settings=self._settings,
            on_settings_changed=self._on_settings_changed,
            on_clear_snow=self._clear_all_snow,
            on_call_plow=self._call_plow_now,
            on_quit=self._quit,
        )

        self._rebuild_overlays()

        app.screenAdded.connect(self._on_screens_changed)
        app.screenRemoved.connect(self._on_screens_changed)
        app.aboutToQuit.connect(self._cleanup)

    @property
    def _intensity(self) -> SnowIntensity:
        return _INTENSITY_MAP.get(self._settings.snow_intensity, SnowIntensity.MEDIUM)

    def _get_sprite_bank(self, dpr: float) -> FlakeSpriteBank:
        key = round(max(1.0, dpr), 2)
        bank = self._sprite_banks.get(key)
        if bank is None:
            bank = FlakeSpriteBank(dpr=key)
            self._sprite_banks[key] = bank
        return bank

    def _apply_settings_to_overlay(self, overlay: OverlayWindow) -> None:
        overlay.set_paused(self._settings.paused)
        overlay.set_intensity(self._intensity)
        overlay.set_melt_enabled(self._settings.melt_on_hover)
        overlay.set_pause_in_fullscreen(self._settings.pause_in_fullscreen)
        overlay.set_sleigh_enabled(self._settings.sleigh_enabled)
        overlay.set_hide_from_screenshots(self._settings.hide_from_screenshots)
        overlay.set_build_snowmen(self._settings.build_snowmen)
        overlay.set_golem_config(
            self._settings.golem_count, self._settings.golems_enabled
        )

    def _on_settings_changed(self, settings: AppSettings) -> None:
        self._settings = settings.normalized()
        self._snowplow.enabled = self._settings.plow_enabled
        self._builder.enabled = self._settings.build_snowmen
        if self._settings.start_with_windows != self._last_autostart:
            set_autostart(self._settings.start_with_windows)
            self._last_autostart = self._settings.start_with_windows
        save_settings(self._settings)
        for overlay in self._overlays:
            self._apply_settings_to_overlay(overlay)

    def _on_overlay_tick(self, dt: float) -> None:
        import time
        now = time.perf_counter()
        if now - self._last_plow_tick_time >= 0.010:
            self._last_plow_tick_time = now
            self._builder.update(dt, self._overlays)
            self._snowplow.update(dt, self._overlays)

    def _toggle_pause_hotkey(self) -> None:
        self._settings.paused = not self._settings.paused
        self._tray.sync_from_settings()
        self._on_settings_changed(self._settings)
        self._logger.info("Global hotkey toggled paused=%s", self._settings.paused)

    def _call_plow_now(self) -> None:
        self._snowplow.call_now(self._overlays)

    def _set_session_paused(self, paused: bool) -> None:
        for overlay in self._overlays:
            overlay.set_session_paused(paused)

    def _on_taskbar_recreated(self) -> None:
        self._tray.recreate()

    def _clear_all_snow(self) -> None:
        for overlay in self._overlays:
            overlay.clear_all_snow()
        self._builder.clear_all(self._overlays)
        self._snowplow.on_clear_all_snow()

    def _rebuild_overlays(self) -> None:
        for overlay in self._overlays:
            overlay.close()
            overlay.deleteLater()
        self._overlays.clear()

        for screen in self._app.screens():
            bank = self._get_sprite_bank(screen.devicePixelRatio())
            overlay = OverlayWindow(
                screen=screen,
                sprite_bank=bank,
                intensity=self._intensity,
                paused=self._settings.paused,
                debug_surfaces=self._debug_surfaces,
                debug_perf=self._debug_perf,
                snowplow=self._snowplow,
                builder=self._builder,
                all_overlays=self._overlays,
                on_frame_tick=self._on_overlay_tick,
                guard=self._guard,
            )
            self._apply_settings_to_overlay(overlay)
            overlay.start()
            self._overlays.append(overlay)

    def _on_screens_changed(self, _screen: QScreen) -> None:
        self._rebuild_overlays()

    def _cleanup(self) -> None:
        self._tray.hide()
        if sys.platform == "win32" and self._msg_hwnd:
            try:
                _UnregisterHotKey(wintypes.HWND(self._msg_hwnd), HOTKEY_QUIT_ID)
                _UnregisterHotKey(wintypes.HWND(self._msg_hwnd), HOTKEY_PAUSE_ID)
                _WTSUnRegisterSessionNotification(wintypes.HWND(self._msg_hwnd))
            except Exception:
                pass
            self._msg_hwnd = 0
        for overlay in self._overlays:
            overlay.close()
        self._overlays.clear()

    def _quit(self) -> None:
        self._tray.hide()
        if not self._overlays:
            self._cleanup()
            self._app.quit()
            return
        for overlay in self._overlays:
            overlay.start_fade_out()
        QTimer.singleShot(350, self._finish_quit)

    def _finish_quit(self) -> None:
        self._cleanup()
        self._app.quit()


def acquire_single_instance_lock() -> QLockFile | None:
    """Acquire single-instance QLockFile; return None if another instance is running."""
    lock_path = QDir.tempPath() + "/DesktopSnow.lock"
    lock = QLockFile(lock_path)
    lock.setStaleLockTime(5000)
    if not lock.tryLock(100):
        # If process was force-killed (e.g. stop.bat), stale lock can be cleared if owner is dead
        if lock.error() == QLockFile.LockError.LockFailedError:
            lock.removeStaleLockFile()
            if lock.tryLock(100):
                return lock
        return None
    return lock


def main() -> int:
    debug_surfaces = "--debug-surfaces" in sys.argv
    debug_perf = "--debug" in sys.argv
    debug_plow = "--debug-plow" in sys.argv
    app = QApplication(sys.argv)
    app.setApplicationName("DesktopSnow")
    app.setQuitOnLastWindowClosed(False)

    lock = acquire_single_instance_lock()
    if lock is None:
        return 0

    _controller = DesktopSnowApp(
        app,
        debug_surfaces=debug_surfaces,
        debug_perf=debug_perf,
        debug_plow=debug_plow,
    )
    try:
        return app.exec()
    finally:
        lock.unlock()


if __name__ == "__main__":
    raise SystemExit(main())

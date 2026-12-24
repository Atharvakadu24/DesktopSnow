"""Win32 top-level window enumeration, DPI mapping, and z-order visibility."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass, field
import sys
import time
from typing import Dict, List, Set, Tuple

import win32api
import win32con
import win32gui
import win32process

CORNER_INSET_PX = 6.0  # Shrink non-taskbar top edge for Win11 rounded corners

# DWM constants
DWMWA_EXTENDED_FRAME_BOUNDS = 9
DWMWA_CLOAKED = 14

_SKIP_CLASSES = frozenset(
    {
        "Progman",
        "WorkerW",
        "DV2ControlHost",
        "EdgeUiInputTopWndClass",
        "EdgeUiInputWndClass",
        "SystemTray_Main",
        "TaskListThumbnailWnd",
        "Windows.UI.Core.CoreWindow",
        "MultitaskingViewFrame",
        "ForegroundStaging",
        "XamlExplorerHostIslandWindow",
        "Shell_Input_Experience",
        "PopupHost",
        "NotifyIconOverflowWindow",
        "TopLevelWindowForOverflowXamlIsland",
        "Shell_DismissalWindow",
        "TaskSwitcherWnd",
        "AltTab",
        "SnippingTool",
        "ScreenClippingWindow",
        "ApplicationManager_DesktopShellWindow",
        "IME",
        "MSCTFIME UI",
    }
)

_TASKBAR_CLASSES = frozenset({"Shell_TrayWnd", "Shell_SecondaryTrayWnd"})

if sys.platform == "win32":
    _dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
    _DwmGetWindowAttribute = _dwmapi.DwmGetWindowAttribute
    _DwmGetWindowAttribute.argtypes = [
        wintypes.HWND,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    _DwmGetWindowAttribute.restype = ctypes.HRESULT

    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _IsIconic = _user32.IsIconic
    _IsIconic.argtypes = [wintypes.HWND]
    _IsIconic.restype = wintypes.BOOL

    _IsZoomed = _user32.IsZoomed
    _IsZoomed.argtypes = [wintypes.HWND]
    _IsZoomed.restype = wintypes.BOOL

    _GetForegroundWindow = _user32.GetForegroundWindow
    _GetForegroundWindow.argtypes = []
    _GetForegroundWindow.restype = wintypes.HWND

    _shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    _SHQueryUserNotificationState = _shell32.SHQueryUserNotificationState
    _SHQueryUserNotificationState.argtypes = [ctypes.POINTER(ctypes.c_int)]
    _SHQueryUserNotificationState.restype = ctypes.HRESULT
else:
    _DwmGetWindowAttribute = None
    _IsIconic = None
    _IsZoomed = None
    _GetForegroundWindow = None
    _SHQueryUserNotificationState = None

_QUNS_RUNNING_D3D_FULL_SCREEN = 3
_QUNS_PRESENTATION_MODE = 4


@dataclass
class Surface:
    """A snow-catching top edge of a window or taskbar in overlay-local logical coords."""

    hwnd: int
    left: float
    right: float
    top_y: float
    z_index: int
    visible_segments: List[Tuple[float, float]] = field(default_factory=list)
    is_taskbar: bool = False
    title: str = ""
    identity: Tuple[int, int, str] = (0, 0, "")


@dataclass
class _RawWindow:
    hwnd: int
    left: int
    top: int
    right: int
    bottom: int
    z_index: int
    is_maximized: bool
    is_taskbar: bool
    title: str = ""
    identity: Tuple[int, int, str] = (0, 0, "")


def _get_dwm_cloaked(hwnd: int) -> int:
    if _DwmGetWindowAttribute is None:
        return 0
    cloaked = wintypes.DWORD(0)
    hr = _DwmGetWindowAttribute(
        wintypes.HWND(hwnd),
        DWMWA_CLOAKED,
        ctypes.byref(cloaked),
        ctypes.sizeof(cloaked),
    )
    if hr == 0:
        return int(cloaked.value)
    return 0


def _get_window_bounds(hwnd: int) -> Tuple[int, int, int, int] | None:
    """Return physical (left, top, right, bottom) using DWM extended frame bounds."""
    if _DwmGetWindowAttribute is not None:
        try:
            rect = wintypes.RECT()
            hr = _DwmGetWindowAttribute(
                wintypes.HWND(hwnd),
                DWMWA_EXTENDED_FRAME_BOUNDS,
                ctypes.byref(rect),
                ctypes.sizeof(rect),
            )
            if hr == 0:
                return int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)
        except Exception:
            pass

    try:
        left, top, right, bottom = win32gui.GetWindowRect(hwnd)
        return int(left), int(top), int(right), int(bottom)
    except Exception:
        return None


def _subtract_interval(
    segments: List[Tuple[float, float]], cut_left: float, cut_right: float
) -> List[Tuple[float, float]]:
    """Subtract [cut_left, cut_right] from a sorted list of [left, right] segments."""
    if cut_right <= cut_left or not segments:
        return segments

    result: List[Tuple[float, float]] = []
    for seg_l, seg_r in segments:
        if cut_right <= seg_l or cut_left >= seg_r:
            result.append((seg_l, seg_r))
        else:
            if cut_left > seg_l:
                result.append((seg_l, cut_left))
            if cut_right < seg_r:
                result.append((cut_right, seg_r))
    return result


def get_monitor_physical_rects() -> Dict[str, Tuple[int, int, int, int]]:
    """Map Windows monitor device names (e.g. '\\\\.\\DISPLAY1') to physical rects."""
    mapping: Dict[str, Tuple[int, int, int, int]] = {}
    if sys.platform != "win32":
        return mapping
    try:
        for hmon, _hdc, _rect in win32api.EnumDisplayMonitors():
            info = win32api.GetMonitorInfo(hmon)
            device = info.get("Device")
            mon_rect = info.get("Monitor")
            if device and mon_rect:
                mapping[str(device)] = (
                    int(mon_rect[0]),
                    int(mon_rect[1]),
                    int(mon_rect[2]),
                    int(mon_rect[3]),
                )
    except Exception:
        pass
    return mapping


class WindowTracker:
    """Enumerates visible Win32 windows in z-order and computes visible top-edge surfaces."""

    def __init__(self, own_hwnds: Set[int] | None = None) -> None:
        self._own_hwnds: Set[int] = set(own_hwnds) if own_hwnds else set()
        self._raw_windows: List[_RawWindow] = []
        self._open_hwnds: Set[int] = set()
        self._epoch: int = 0
        self._last_visible_list: List[int] = []
        self._last_fg: int = 0
        self._last_full_scan: float = 0.0
        self._first_seen: Dict[int, float] = {}
        self.min_window_age_sec: float = 1.0

    def set_own_hwnds(self, hwnds: Set[int]) -> None:
        self._own_hwnds = set(hwnds)

    @property
    def epoch(self) -> int:
        """Monotonic counter incremented whenever window list or bounds change."""
        return self._epoch

    @property
    def open_hwnds(self) -> Set[int]:
        """Set of all non-minimized, non-cloaked, visible window HWNDs from last poll."""
        return self._open_hwnds

    def poll(self) -> None:
        """Enumerate top-level windows in z-order (with cheap change-detection)."""
        if sys.platform != "win32":
            self._raw_windows = []
            self._open_hwnds = set()
            return

        now = time.perf_counter()
        fg = int(_GetForegroundWindow() or 0) if _GetForegroundWindow is not None else 0
        quick_hwnds: List[int] = []

        def _quick_cb(hwnd: int, _lparam: int) -> bool:
            try:
                if hwnd not in self._own_hwnds and win32gui.IsWindowVisible(hwnd):
                    quick_hwnds.append(int(hwnd))
            except Exception:
                pass
            return True

        try:
            win32gui.EnumWindows(_quick_cb, 0)
        except Exception:
            pass

        if (
            self._raw_windows
            and quick_hwnds == self._last_visible_list
            and fg == self._last_fg
            and (now - self._last_full_scan) < 1.0
        ):
            self.fast_refresh()
            return

        self._last_visible_list = quick_hwnds
        self._last_fg = fg
        self._last_full_scan = now

        collected: List[_RawWindow] = []
        open_set: Set[int] = set()
        z_counter = 0

        for hwnd in quick_hwnds:
            try:
                if _IsIconic is not None and _IsIconic(wintypes.HWND(hwnd)):
                    continue

                cls_name = win32gui.GetClassName(hwnd)
                is_taskbar = cls_name in _TASKBAR_CLASSES
                if cls_name in _SKIP_CLASSES:
                    continue

                if _get_dwm_cloaked(hwnd) != 0:
                    continue

                if not is_taskbar:
                    ex_style = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
                    is_tool = bool(ex_style & win32con.WS_EX_TOOLWINDOW)
                    is_app = bool(ex_style & win32con.WS_EX_APPWINDOW)
                    is_noactivate = bool(ex_style & 0x08000000)  # WS_EX_NOACTIVATE
                    is_topmost = bool(ex_style & win32con.WS_EX_TOPMOST)
                    if is_tool and not is_app:
                        continue
                    if is_noactivate and not is_app:
                        continue
                    # Skip transient topmost popups/toasts/flyouts that aren't real app windows
                    if is_topmost and not is_app:
                        continue
                    if (ex_style & win32con.WS_EX_TRANSPARENT) and (
                        ex_style & win32con.WS_EX_LAYERED
                    ):
                        continue

                bounds = _get_window_bounds(hwnd)
                if bounds is None:
                    continue
                left, top, right, bottom = bounds
                if right - left <= 24 or bottom - top <= 8:
                    continue

                if not is_taskbar and self.min_window_age_sec > 0.0:
                    seen_at = self._first_seen.get(hwnd)
                    if seen_at is None:
                        self._first_seen[hwnd] = now
                        continue
                    if now - seen_at < self.min_window_age_sec:
                        continue

                is_max = (
                    bool(_IsZoomed(wintypes.HWND(hwnd)))
                    if (_IsZoomed is not None and not is_taskbar)
                    else False
                )
                try:
                    title = win32gui.GetWindowText(hwnd) or cls_name
                except Exception:
                    title = cls_name
                try:
                    _, pid = win32process.GetWindowThreadProcessId(hwnd)
                except Exception:
                    pid = 0

                collected.append(
                    _RawWindow(
                        hwnd=int(hwnd),
                        left=left,
                        top=top,
                        right=right,
                        bottom=bottom,
                        z_index=z_counter,
                        is_maximized=is_max,
                        is_taskbar=is_taskbar,
                        title=title,
                        identity=(int(hwnd), int(pid), cls_name),
                    )
                )
                if not is_max:
                    open_set.add(int(hwnd))
                z_counter += 1
            except Exception:
                continue

        self._raw_windows = collected
        self._open_hwnds = open_set
        self._epoch += 1

    def fast_refresh(self) -> bool:
        """Re-read bounds only for already-tracked HWNDs; return True if any changed."""
        if sys.platform != "win32" or not self._raw_windows:
            return False

        changed = False
        for win in self._raw_windows:
            try:
                bounds = _get_window_bounds(win.hwnd)
                if bounds is None:
                    continue
                left, top, right, bottom = bounds
                if right - left <= 4 or bottom - top <= 4:
                    continue
                if (
                    left != win.left
                    or top != win.top
                    or right != win.right
                    or bottom != win.bottom
                ):
                    win.left = left
                    win.top = top
                    win.right = right
                    win.bottom = bottom
                    changed = True
            except Exception:
                continue

        if changed:
            self._epoch += 1
        return changed

    def is_monitor_fullscreen(
        self,
        phys_left: int,
        phys_top: int,
        phys_right: int,
        phys_bottom: int,
    ) -> bool:
        """Return True if a non-shell foreground window covers this monitor or D3D fullscreen is active."""
        if sys.platform != "win32":
            return False

        try:
            if _SHQueryUserNotificationState is not None:
                state = ctypes.c_int(0)
                if _SHQueryUserNotificationState(ctypes.byref(state)) == 0:
                    if state.value in (
                        _QUNS_RUNNING_D3D_FULL_SCREEN,
                        _QUNS_PRESENTATION_MODE,
                    ):
                        # Only treat D3D/presentation as covering the monitor containing the foreground window
                        fg = int(_GetForegroundWindow() or 0) if _GetForegroundWindow else 0
                        if fg:
                            b = _get_window_bounds(fg)
                            if b and b[2] > phys_left and b[0] < phys_right and b[3] > phys_top and b[1] < phys_bottom:
                                return True

            if _GetForegroundWindow is None:
                return False
            fg = int(_GetForegroundWindow() or 0)
            if not fg or fg in self._own_hwnds:
                return False
            if not win32gui.IsWindowVisible(fg):
                return False
            cls_name = win32gui.GetClassName(fg)
            if cls_name in _SKIP_CLASSES or cls_name in _TASKBAR_CLASSES:
                return False
            if _get_dwm_cloaked(fg) != 0:
                return False

            bounds = _get_window_bounds(fg)
            if bounds is None:
                return False
            fl, ft, fr, fb = bounds
            return (
                fl <= phys_left + 2
                and ft <= phys_top + 2
                and fr >= phys_right - 2
                and fb >= phys_bottom - 2
            )
        except Exception:
            return False

    def get_surfaces_for_monitor(
        self,
        phys_left: int,
        phys_top: int,
        phys_right: int,
        phys_bottom: int,
        dpr: float,
    ) -> List[Surface]:
        """Compute z-order visible top-edge surfaces in local logical coords for one monitor."""
        scale = max(1.0, float(dpr))
        inv_scale = 1.0 / scale
        mon_w_logical = (phys_right - phys_left) * inv_scale
        mon_h_logical = (phys_bottom - phys_top) * inv_scale

        surfaces: List[Surface] = []
        occluders: List[_RawWindow] = []

        for win in self._raw_windows:
            # Check if window's top edge or body is relevant to this monitor.
            if not win.is_maximized:
                # Top edge must be within the monitor's vertical bounds (allow slight negative border)
                if phys_top - 8 <= win.top < phys_bottom and win.right > phys_left and win.left < phys_right:
                    # Clip horizontal span to this monitor in physical pixels
                    span_l = max(float(win.left), float(phys_left))
                    span_r = min(float(win.right), float(phys_right))

                    if span_r - span_l > 2.0:
                        segments: List[Tuple[float, float]] = [(span_l, span_r)]
                        top_y_phys = float(win.top)

                        for occ in occluders:
                            if win.is_taskbar:
                                break
                            if occ.top <= top_y_phys <= occ.bottom:
                                segments = _subtract_interval(
                                    segments, float(occ.left), float(occ.right)
                                )
                                if not segments:
                                    break

                        # Convert window bounds and visible segments to overlay-local logical coords.
                        local_left = (win.left - phys_left) * inv_scale
                        local_right = (win.right - phys_left) * inv_scale
                        local_top_y = (win.top - phys_top) * inv_scale
                        if not win.is_taskbar and (local_right - local_left) > CORNER_INSET_PX * 3:
                            # Inset for Windows 11 rounded corners
                            if win.left >= phys_left:
                                local_left += CORNER_INSET_PX
                            if win.right <= phys_right:
                                local_right -= CORNER_INSET_PX

                        local_segments = []
                        for sl, sr in segments:
                            ls_l = max(local_left, (sl - phys_left) * inv_scale)
                            ls_r = min(local_right, (sr - phys_left) * inv_scale)
                            if ls_r - ls_l >= 2.0:
                                local_segments.append((ls_l, ls_r))

                        if -8.0 <= local_top_y <= mon_h_logical and local_right > 0.0 and local_left < mon_w_logical:
                            local_top_y = max(0.0, local_top_y)
                            surfaces.append(
                                Surface(
                                    hwnd=win.hwnd,
                                    left=local_left,
                                    right=local_right,
                                    top_y=local_top_y,
                                    z_index=win.z_index,
                                    visible_segments=local_segments,
                                    is_taskbar=win.is_taskbar,
                                    title=win.title,
                                    identity=win.identity,
                                )
                            )

            # Every visible window (including maximized ones) occludes windows behind it.
            occluders.append(win)

        return surfaces

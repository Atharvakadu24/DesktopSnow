"""Persistent JSON settings and Windows Registry autostart management."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import sys
from typing import Any, Dict

if sys.platform == "win32":
    import winreg
else:
    winreg = None  # type: ignore[assignment]

RUN_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
APP_REG_NAME = "DesktopSnow"


def get_settings_path() -> Path:
    appdata = os.environ.get("APPDATA") or os.path.expanduser("~")
    return Path(appdata) / "DesktopSnow" / "settings.json"


def _autostart_command() -> str:
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    exe = Path(sys.executable)
    pythonw = exe.with_name("pythonw.exe")
    runner = str(pythonw) if pythonw.exists() else str(exe)
    script = str(Path(__file__).resolve().parent.parent / "main.py")
    return f'"{runner}" "{script}"'


def set_autostart(enabled: bool) -> bool:
    """Enable or disable HKCU Run registry entry for DesktopSnow."""
    if winreg is None:
        return False
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, RUN_REG_PATH, 0, winreg.KEY_SET_VALUE
        ) as key:
            if enabled:
                winreg.SetValueEx(key, APP_REG_NAME, 0, winreg.REG_SZ, _autostart_command())
            else:
                try:
                    winreg.DeleteValue(key, APP_REG_NAME)
                except FileNotFoundError:
                    pass
        return True
    except OSError:
        return False


@dataclass
class AppSettings:
    """User-configurable runtime settings."""

    paused: bool = False
    snow_intensity: str = "medium"
    golem_count: int = 3
    golems_enabled: bool = True
    melt_on_hover: bool = True
    start_with_windows: bool = False
    pause_in_fullscreen: bool = True
    sleigh_enabled: bool = True
    plow_enabled: bool = True
    hide_from_screenshots: bool = False
    build_snowmen: bool = True

    def normalized(self) -> "AppSettings":
        intensity = str(self.snow_intensity).lower()
        if intensity not in ("light", "medium", "heavy"):
            intensity = "medium"
        count = max(0, min(4, int(self.golem_count)))
        return AppSettings(
            paused=bool(self.paused),
            snow_intensity=intensity,
            golem_count=count,
            golems_enabled=bool(self.golems_enabled),
            melt_on_hover=bool(self.melt_on_hover),
            start_with_windows=bool(self.start_with_windows),
            pause_in_fullscreen=bool(self.pause_in_fullscreen),
            sleigh_enabled=bool(self.sleigh_enabled),
            plow_enabled=bool(self.plow_enabled),
            hide_from_screenshots=bool(self.hide_from_screenshots),
            build_snowmen=bool(self.build_snowmen),
        )


def _coerce_bool(val: Any, default: bool) -> bool:
    return val if isinstance(val, bool) else default


def load_settings(path: Path | None = None) -> AppSettings:
    """Load settings from JSON; back up corrupted files as settings.json.bad."""
    target = path or get_settings_path()
    try:
        if not target.exists():
            return AppSettings()
        raw: Dict[str, Any] = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("settings root is not a JSON object")

        defaults = AppSettings()
        intensity = raw.get("snow_intensity", defaults.snow_intensity)
        if not isinstance(intensity, str) or intensity.lower() not in ("light", "medium", "heavy"):
            intensity = defaults.snow_intensity
        golem_count = raw.get("golem_count", defaults.golem_count)
        if not isinstance(golem_count, int) or isinstance(golem_count, bool):
            golem_count = defaults.golem_count

        return AppSettings(
            paused=_coerce_bool(raw.get("paused"), defaults.paused),
            snow_intensity=intensity,
            golem_count=golem_count,
            golems_enabled=_coerce_bool(raw.get("golems_enabled"), defaults.golems_enabled),
            melt_on_hover=_coerce_bool(raw.get("melt_on_hover"), defaults.melt_on_hover),
            start_with_windows=_coerce_bool(raw.get("start_with_windows"), defaults.start_with_windows),
            pause_in_fullscreen=_coerce_bool(raw.get("pause_in_fullscreen"), defaults.pause_in_fullscreen),
            sleigh_enabled=_coerce_bool(raw.get("sleigh_enabled"), defaults.sleigh_enabled),
            plow_enabled=_coerce_bool(raw.get("plow_enabled"), defaults.plow_enabled),
            hide_from_screenshots=_coerce_bool(raw.get("hide_from_screenshots"), defaults.hide_from_screenshots),
            build_snowmen=_coerce_bool(raw.get("build_snowmen"), defaults.build_snowmen),
        ).normalized()
    except Exception:
        try:
            if target.exists():
                bad_path = target.with_name(target.name + ".bad")
                os.replace(target, bad_path)
        except OSError:
            pass
        fresh = AppSettings()
        save_settings(fresh, target)
        return fresh


def save_settings(settings: AppSettings, path: Path | None = None) -> None:
    """Atomically persist settings to JSON via a temporary file."""
    target = path or get_settings_path()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_text(
            json.dumps(asdict(settings.normalized()), indent=2),
            encoding="utf-8",
        )
        os.replace(tmp, target)
    except OSError:
        pass

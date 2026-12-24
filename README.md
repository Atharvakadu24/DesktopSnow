# ❄️ DesktopSnow

A lightweight, click-through Windows desktop snow overlay. Snow falls across your screen, piles onto window edges and the taskbar, melts on hover, and features wandering snow golems and an autonomous snowplow.

## Features

- **Layered snowfall**: 3 depth layers with gusty wind and natural flutter.
- **Window & taskbar snow piles**: Tracks visible window top edges in z-order, follows dragged windows, and bursts into puffs when closed.
- **Hover to melt**: Move the cursor over a pile (~0.6 s) to melt it away with droplets and puffs.
- **Build Snowmen**: Click and hold on any snow pile to scoop a snowball, roll it along a pile to grow it, throw or stack 3 balls into a snowman, drag snowmen around, or right-click to remove them.
- **Snow golems**: Small pumpkin-headed snowmen that walk, throw snowballs, wave at the cursor, and hop away if startled.
- **Snowplow**: Automatically clears untouched piles into a growing snow berm and dumps it off the edge.
- **Unobtrusive**: Click-through, never steals focus, hidden from `Alt+Tab`, multi-monitor & high-DPI aware, and auto-pauses in fullscreen.

## Quick Start

Requires **Windows 10/11** and **Python 3.11+**.

```powershell
git clone https://github.com/Atharvakadu24/DesktopSnow.git
cd DesktopSnow
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\pythonw.exe main.py
```

## Controls

- **System Tray** (snowflake icon, check `^` overflow if hidden): Pause/Resume, Snow Intensity (`Light`/`Medium`/`Heavy`), Golem Count (`0–4`), feature toggles (including **Build Snowmen**), Call Snowplow Now, Clear All Snow, Start with Windows, Open Log Folder, Quit.
- **Hotkeys**: `Ctrl+Alt+Shift+P` (Pause/Resume), `Ctrl+Alt+Shift+Q` (Quit).
- **Emergency stop**: `.\stop.bat`

## Building Executable

```powershell
.\build.bat
```

Outputs `dist\DesktopSnow.exe` (single-file) and `dist\DesktopSnow_dir\DesktopSnow.exe` (folder). If Windows SmartScreen blocks the unsigned `.exe`, run from source using `pythonw.exe main.py`.

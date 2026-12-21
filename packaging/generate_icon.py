"""Generate packaging/snowflake.ico for the DesktopSnow executable."""

from __future__ import annotations

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication

from desktopsnow.tray import create_snowflake_tray_icon


def main() -> int:
    _app = QApplication.instance() or QApplication(sys.argv)
    icon = create_snowflake_tray_icon()
    pixmap = icon.pixmap(64, 64)
    out = Path(__file__).resolve().with_name("snowflake.ico")
    if not pixmap.save(str(out), "ICO"):
        print("Failed to save snowflake.ico", file=sys.stderr)
        return 1
    print(f"Generated {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

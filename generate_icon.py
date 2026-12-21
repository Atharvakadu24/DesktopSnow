"""Generate snowflake.ico for the DesktopSnow executable."""

from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication

from tray import create_snowflake_tray_icon


def main() -> int:
    _app = QApplication.instance() or QApplication(sys.argv)
    icon = create_snowflake_tray_icon()
    pixmap = icon.pixmap(64, 64)
    if not pixmap.save("snowflake.ico", "ICO"):
        print("Failed to save snowflake.ico", file=sys.stderr)
        return 1
    print("Generated snowflake.ico")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

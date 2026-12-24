"""System tray icon and full live-settings menu for DesktopSnow."""

from __future__ import annotations

import math
from typing import Callable

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QAction, QActionGroup, QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from .logging_setup import open_log_folder
from .settings import AppSettings
from .snow_system import SnowIntensity


def create_snowflake_tray_icon() -> QIcon:
    """Generate a crisp multi-resolution snowflake icon in code."""
    icon = QIcon()
    for size in (16, 24, 32, 48, 64):
        pixmap = QPixmap(size, size)
        pixmap.fill(Qt.GlobalColor.transparent)

        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        cx = size / 2.0
        cy = size / 2.0
        radius = size * 0.42

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(24, 56, 98, 235))
        painter.drawEllipse(QPointF(cx, cy), size * 0.46, size * 0.46)

        pen = QPen(QColor(245, 250, 255))
        pen.setWidthF(max(1.2, size * 0.075))
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)

        for i in range(6):
            angle = i * (math.pi / 3.0)
            cos_a = math.cos(angle)
            sin_a = math.sin(angle)
            painter.drawLine(
                QPointF(cx, cy),
                QPointF(cx + cos_a * radius, cy + sin_a * radius),
            )
            bx0 = cx + cos_a * (radius * 0.62)
            by0 = cy + sin_a * (radius * 0.62)
            blen = radius * 0.28
            for side in (-0.55, 0.55):
                painter.drawLine(
                    QPointF(bx0, by0),
                    QPointF(
                        bx0 + math.cos(angle + side) * blen,
                        by0 + math.sin(angle + side) * blen,
                    ),
                )

        painter.end()
        icon.addPixmap(pixmap)

    return icon


class TrayController:
    """Manages the QSystemTrayIcon, context menu, and live setting callbacks."""

    def __init__(
        self,
        app: QApplication,
        settings: AppSettings,
        on_settings_changed: Callable[[AppSettings], None],
        on_clear_snow: Callable[[], None],
        on_call_plow: Callable[[], None],
        on_quit: Callable[[], None],
    ) -> None:
        self._app = app
        self._settings = settings
        self._on_settings_changed = on_settings_changed
        self._on_clear_snow = on_clear_snow
        self._on_call_plow = on_call_plow
        self._on_quit = on_quit

        self._icon = create_snowflake_tray_icon()
        self._tray = QSystemTrayIcon(self._icon, parent=app)
        self._tray.setToolTip("DesktopSnow")
        self._menu: QMenu | None = None
        self._pause_action: QAction | None = None
        self._build_menu()
        self._tray.show()

    @property
    def is_visible(self) -> bool:
        return self._tray.isVisible()

    def recreate(self) -> None:
        """Recreate the tray icon (e.g. after explorer.exe restarts)."""
        self._tray.hide()
        self._tray.deleteLater()
        self._tray = QSystemTrayIcon(self._icon, parent=self._app)
        self._tray.setToolTip("DesktopSnow")
        if self._menu is not None:
            self._tray.setContextMenu(self._menu)
        self._tray.show()

    def hide(self) -> None:
        self._tray.hide()

    def _build_menu(self) -> None:
        menu = QMenu()
        self._menu = menu

        self._pause_action = QAction(
            "Resume" if self._settings.paused else "Pause", menu
        )
        self._pause_action.triggered.connect(self._toggle_pause)
        menu.addAction(self._pause_action)

        # Snow Intensity radio group
        intensity_menu = menu.addMenu("Snow Intensity")
        intensity_group = QActionGroup(intensity_menu)
        intensity_group.setExclusive(True)
        for preset in SnowIntensity:
            act = QAction(preset.label, intensity_menu, checkable=True)
            act.setChecked(preset.label.lower() == self._settings.snow_intensity)
            act.triggered.connect(lambda _c, p=preset: self._set_intensity(p))
            intensity_group.addAction(act)
            intensity_menu.addAction(act)

        # Golem Count 0..4 radio group
        golem_menu = menu.addMenu("Golem Count")
        golem_group = QActionGroup(golem_menu)
        golem_group.setExclusive(True)
        for count in range(5):
            act = QAction(str(count), golem_menu, checkable=True)
            act.setChecked(count == self._settings.golem_count)
            act.triggered.connect(lambda _c, n=count: self._set_golem_count(n))
            golem_group.addAction(act)
            golem_menu.addAction(act)

        golems_act = QAction("Enable Golems", menu, checkable=True)
        golems_act.setChecked(self._settings.golems_enabled)
        golems_act.triggered.connect(self._toggle_golems)
        menu.addAction(golems_act)

        melt_act = QAction("Melt on Hover", menu, checkable=True)
        melt_act.setChecked(self._settings.melt_on_hover)
        melt_act.triggered.connect(self._toggle_melt)
        menu.addAction(melt_act)

        fs_act = QAction("Pause in Fullscreen", menu, checkable=True)
        fs_act.setChecked(self._settings.pause_in_fullscreen)
        fs_act.triggered.connect(self._toggle_fullscreen_pause)
        menu.addAction(fs_act)

        cap_act = QAction("Hide from Screenshots", menu, checkable=True)
        cap_act.setChecked(self._settings.hide_from_screenshots)
        cap_act.triggered.connect(self._toggle_hide_from_screenshots)
        menu.addAction(cap_act)

        sleigh_act = QAction("Santa Sleigh", menu, checkable=True)
        sleigh_act.setChecked(self._settings.sleigh_enabled)
        sleigh_act.triggered.connect(self._toggle_sleigh)
        menu.addAction(sleigh_act)

        plow_act = QAction("Snowplow", menu, checkable=True)
        plow_act.setChecked(self._settings.plow_enabled)
        plow_act.triggered.connect(self._toggle_plow)
        menu.addAction(plow_act)

        build_act = QAction("Build Snowmen", menu, checkable=True)
        build_act.setChecked(self._settings.build_snowmen)
        build_act.triggered.connect(self._toggle_build_snowmen)
        menu.addAction(build_act)

        call_plow_act = QAction("Call Snowplow Now", menu)
        call_plow_act.triggered.connect(self._on_call_plow)
        menu.addAction(call_plow_act)

        autostart_act = QAction("Start with Windows", menu, checkable=True)
        autostart_act.setChecked(self._settings.start_with_windows)
        autostart_act.triggered.connect(self._toggle_autostart)
        menu.addAction(autostart_act)

        menu.addSeparator()

        clear_act = QAction("Clear All Snow", menu)
        clear_act.triggered.connect(self._on_clear_snow)
        menu.addAction(clear_act)

        log_act = QAction("Open Log Folder", menu)
        log_act.triggered.connect(open_log_folder)
        menu.addAction(log_act)

        quit_act = QAction("Quit", menu)
        quit_act.triggered.connect(self._on_quit)
        menu.addAction(quit_act)

        self._tray.setContextMenu(menu)

    def sync_from_settings(self) -> None:
        """Refresh tray menu checkmarks/labels (e.g. after a global hotkey toggle)."""
        if self._pause_action is not None:
            self._pause_action.setText("Resume" if self._settings.paused else "Pause")

    def _toggle_pause(self) -> None:
        self._settings.paused = not self._settings.paused
        if self._pause_action is not None:
            self._pause_action.setText("Resume" if self._settings.paused else "Pause")
        self._on_settings_changed(self._settings)

    def _set_intensity(self, preset: SnowIntensity) -> None:
        self._settings.snow_intensity = preset.label.lower()
        self._on_settings_changed(self._settings)

    def _set_golem_count(self, count: int) -> None:
        self._settings.golem_count = count
        self._on_settings_changed(self._settings)

    def _toggle_golems(self, checked: bool) -> None:
        self._settings.golems_enabled = checked
        self._on_settings_changed(self._settings)

    def _toggle_melt(self, checked: bool) -> None:
        self._settings.melt_on_hover = checked
        self._on_settings_changed(self._settings)

    def _toggle_fullscreen_pause(self, checked: bool) -> None:
        self._settings.pause_in_fullscreen = checked
        self._on_settings_changed(self._settings)

    def _toggle_hide_from_screenshots(self, checked: bool) -> None:
        self._settings.hide_from_screenshots = checked
        self._on_settings_changed(self._settings)

    def _toggle_sleigh(self, checked: bool) -> None:
        self._settings.sleigh_enabled = checked
        self._on_settings_changed(self._settings)

    def _toggle_plow(self, checked: bool) -> None:
        self._settings.plow_enabled = checked
        self._on_settings_changed(self._settings)

    def _toggle_build_snowmen(self, checked: bool) -> None:
        self._settings.build_snowmen = checked
        self._on_settings_changed(self._settings)

    def _toggle_autostart(self, checked: bool) -> None:
        self._settings.start_with_windows = checked
        self._on_settings_changed(self._settings)

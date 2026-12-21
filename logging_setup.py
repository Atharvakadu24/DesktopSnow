"""Rotating file logging, Qt message routing, crash hooks, and subsystem fault isolation."""

from __future__ import annotations

from collections import deque
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import sys
import time
from typing import Deque, Dict, Set

from PySide6.QtCore import QtMsgType, qInstallMessageHandler


def get_log_dir() -> Path:
    appdata = os.environ.get("APPDATA") or os.path.expanduser("~")
    return Path(appdata) / "DesktopSnow" / "logs"


def get_log_path() -> Path:
    return get_log_dir() / "desktopsnow.log"


def setup_logging() -> logging.Logger:
    """Configure rotating file logger (1 MB, 3 backups) and exception hooks."""
    logger = logging.getLogger("DesktopSnow")
    if logger.handlers:
        return logger

    logger.setLevel(logging.INFO)
    log_dir = get_log_dir()
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(
            get_log_path(),
            maxBytes=1_000_000,
            backupCount=3,
            encoding="utf-8",
        )
        fmt = logging.Formatter(
            "%(asctime)s [%(levelname)s] %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
        handler.setFormatter(fmt)
        logger.addHandler(handler)
    except OSError:
        logger.addHandler(logging.NullHandler())

    def _excepthook(exc_type, exc_value, exc_tb) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_tb)
            return
        logger.critical(
            "Uncaught exception", exc_info=(exc_type, exc_value, exc_tb)
        )
        sys.__excepthook__(exc_type, exc_value, exc_tb)

    sys.excepthook = _excepthook

    def _qt_msg_handler(mode: QtMsgType, _context, message: str) -> None:
        if mode == QtMsgType.QtFatalMsg:
            logger.critical("QtFatal: %s", message)
        elif mode == QtMsgType.QtCriticalMsg:
            logger.error("QtCritical: %s", message)
        elif mode == QtMsgType.QtWarningMsg:
            logger.warning("QtWarning: %s", message)

    qInstallMessageHandler(_qt_msg_handler)
    return logger


def open_log_folder() -> None:
    """Open the log directory in Windows Explorer."""
    log_dir = get_log_dir()
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        if sys.platform == "win32":
            os.startfile(str(log_dir))
    except OSError:
        pass


class SubsystemGuard:
    """Disables a subsystem for the session if it throws >5 times in 10 seconds."""

    MAX_ERRORS = 5
    WINDOW_SEC = 10.0

    def __init__(self, logger: logging.Logger) -> None:
        self._logger = logger
        self._errors: Dict[str, Deque[float]] = {}
        self._disabled: Set[str] = set()

    def is_enabled(self, name: str) -> bool:
        return name not in self._disabled

    def record_error(self, name: str, exc: BaseException) -> bool:
        """Record an error for subsystem `name`. Returns True if still enabled."""
        if name in self._disabled:
            return False
        now = time.monotonic()
        dq = self._errors.setdefault(name, deque())
        dq.append(now)
        while dq and now - dq[0] > self.WINDOW_SEC:
            dq.popleft()
        self._logger.exception("Error in subsystem '%s': %s", name, exc)
        if len(dq) > self.MAX_ERRORS:
            self._disabled.add(name)
            self._logger.error(
                "Subsystem '%s' disabled for this session (>%d errors in %.0fs)",
                name,
                self.MAX_ERRORS,
                self.WINDOW_SEC,
            )
            return False
        return True

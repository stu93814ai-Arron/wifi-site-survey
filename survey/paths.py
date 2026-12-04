"""Paths for a source checkout and a PyInstaller onedir build.

Writable survey data stays beside the program. It is not placed in a
onefile temp extract, and it does not follow this development PC's disk.
"""
from __future__ import annotations

import sys
from pathlib import Path


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def app_dir() -> Path:
    """Folder the user copies. The exe and the data directory live here."""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def resource_dir() -> Path:
    """Read-only files shipped with the program (onedir: the folder beside the exe)."""
    if is_frozen():
        bundled = getattr(sys, "_MEIPASS", None)
        if bundled:
            return Path(bundled)
    return app_dir()


def web_dir() -> Path:
    bundled = resource_dir() / "web"
    if (bundled / "index.html").is_file():
        return bundled
    return app_dir() / "web"


def data_dir() -> Path:
    """Survey projects. Always beside the exe, including after the app is frozen."""
    return app_dir() / "data" / "projects"

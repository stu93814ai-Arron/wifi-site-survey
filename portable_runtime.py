"""PyInstaller runtime hook. Keep native DLL lookup beside the frozen program."""
from __future__ import annotations

import os
import sys


def _add(path: str) -> None:
    if not path or not os.path.isdir(path):
        return
    os.environ["PATH"] = path + os.pathsep + os.environ.get("PATH", "")
    if hasattr(os, "add_dll_directory"):
        os.add_dll_directory(path)


if getattr(sys, "frozen", False):
    base = getattr(sys, "_MEIPASS", None)
    if base:
        _add(base)
        _add(os.path.join(base, "webview", "lib"))
        _add(os.path.join(base, "webview", "lib", "runtimes", "win-x64", "native"))

"""Права администратора: проверка и перезапуск программы с повышением (нужно для разгона GPU)."""
from __future__ import annotations

import os
import sys


def is_admin() -> bool:
    if sys.platform != "win32":
        return os.geteuid() == 0 if hasattr(os, "geteuid") else False
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001
        return False


def relaunch_as_admin() -> bool:
    """Запускает новую копию с запросом UAC. True, если пользователь согласился."""
    if sys.platform != "win32":
        return False
    import ctypes
    if getattr(sys, "frozen", False):
        exe, args = sys.executable, []
    else:
        exe, args = sys.executable, [os.path.abspath(sys.argv[0])]
    args += [a for a in sys.argv[1:] if a != "--elevated"] + ["--elevated"]
    params = " ".join(f'"{a}"' if " " in a else a for a in args)
    return ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, params, None, 1) > 32

"""Автозапуск с Windows и «страж» (перезапуск через планировщик, если программа упала)."""
from __future__ import annotations

import logging
import os
import subprocess
import sys

log = logging.getLogger("gameboost.autostart")

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE = "PlayBoosted"
TASK = "PlayBoostedWatchdog"
LEGACY_VALUE = "GameBoost"
LEGACY_TASK = "GameBoostWatchdog"


def launch_command() -> list[str]:
    """Команда запуска без консольного окна."""
    if getattr(sys, "frozen", False):
        return [sys.executable, "--minimized"]
    py = sys.executable
    pyw = os.path.join(os.path.dirname(py), "pythonw.exe")
    if os.path.exists(pyw):
        py = pyw
    main = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "main.py"))
    return [py, main, "--minimized"]


def _cmdline() -> str:
    return subprocess.list2cmdline(launch_command())


def set_autostart(enabled: bool) -> bool:
    if sys.platform != "win32":
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            try:
                winreg.DeleteValue(k, LEGACY_VALUE)          # запись от старого названия, чтобы не было двух копий
            except FileNotFoundError:
                pass
            if enabled:
                winreg.SetValueEx(k, VALUE, 0, winreg.REG_SZ, _cmdline())
            else:
                try:
                    winreg.DeleteValue(k, VALUE)
                except FileNotFoundError:
                    pass
        return True
    except OSError as e:
        log.warning("autostart: %s", e)
        return False


def is_autostart() -> bool:
    if sys.platform != "win32":
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            for name in (VALUE, LEGACY_VALUE):
                try:
                    winreg.QueryValueEx(k, name)
                    return True
                except FileNotFoundError:
                    continue
    except OSError:
        pass
    return False


def set_watchdog(enabled: bool) -> bool:
    """Задача планировщика раз в 5 минут запускает программу; второй экземпляр сам завершится."""
    if sys.platform != "win32":
        return False
    flags = 0x08000000
    try:
        subprocess.run(["schtasks", "/Delete", "/TN", LEGACY_TASK, "/F"], capture_output=True, text=True, creationflags=flags)
        if enabled:
            r = subprocess.run(["schtasks", "/Create", "/TN", TASK, "/TR", _cmdline(), "/SC", "MINUTE",
                                "/MO", "5", "/F"], capture_output=True, text=True, creationflags=flags)
        else:
            r = subprocess.run(["schtasks", "/Delete", "/TN", TASK, "/F"], capture_output=True,
                               text=True, creationflags=flags)
            return True  # если задачи не было, это тоже нормально
        if r.returncode != 0:
            log.warning("schtasks: %s", r.stderr or r.stdout)
        return r.returncode == 0
    except Exception as e:  # noqa: BLE001
        log.warning("watchdog: %s", e)
        return False

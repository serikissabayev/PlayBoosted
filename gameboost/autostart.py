"""Автозапуск с Windows и «страж» (перезапуск через планировщик, если программа упала)."""
from __future__ import annotations

import logging
import os
import subprocess
import sys

log = logging.getLogger("gameboost.autostart")

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE = "PlayBoosted"
OLD_SHARED_TASK = "PlayBoostedWatchdog"         # прежнее общее имя: учётные записи перезаписывали задачу друг у друга


def _task_name() -> str:
    from .session import user_tag
    return f"PlayBoostedWatchdog-{user_tag()}"


TASK = _task_name()
LEGACY_VALUE = "GameBoost"
LEGACY_TASK = "GameBoostWatchdog"


LINUX_LAUNCHER = "/usr/bin/playboosted"        # из пакета .deb: правильно выставляет окружение Qt


def launch_command() -> list[str]:
    """Команда запуска без консольного окна."""
    if getattr(sys, "frozen", False):
        if sys.platform.startswith("linux") and os.path.exists(LINUX_LAUNCHER):
            return [LINUX_LAUNCHER, "--minimized"]
        return [sys.executable, "--minimized"]
    py = sys.executable
    pyw = os.path.join(os.path.dirname(py), "pythonw.exe")
    if os.path.exists(pyw):
        py = pyw
    main = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "main.py"))
    return [py, main, "--minimized"]


def _cmdline() -> str:
    return subprocess.list2cmdline(launch_command())


def _xdg_config() -> str:
    return os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")


def desktop_entry(exec_line: str) -> str:
    return ("[Desktop Entry]\nType=Application\nName=PlayBoosted\nComment=Game power mode switcher\n"
            f"Exec={exec_line}\nIcon=playboosted\nTerminal=false\nCategories=Utility;\n"
            "X-GNOME-Autostart-enabled=true\n")


def _exec_line() -> str:
    import shlex
    return " ".join(shlex.quote(a) for a in launch_command())


def _linux_autostart_path() -> str:
    return os.path.join(_xdg_config(), "autostart", "playboosted.desktop")


def _systemd_dir() -> str:
    return os.path.join(_xdg_config(), "systemd", "user")


def _set_linux_autostart(enabled: bool) -> bool:
    path = _linux_autostart_path()
    try:
        if enabled:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write(desktop_entry(_exec_line()))
        elif os.path.exists(path):
            os.remove(path)
        return True
    except OSError as e:
        log.warning("autostart: %s", e)
        return False


def watchdog_service(exec_line: str) -> str:
    """Служба запускает программу; если она уже работает, вторая копия сразу выходит и служба завершается.
    Если программу запустил таймер, она живёт под этой службой, а следующий запуск таймера её не трогает."""
    return ("[Unit]\nDescription=PlayBoosted watchdog\nAfter=graphical-session.target\n\n"
            f"[Service]\nType=exec\nExecStart={exec_line}\n")


def _set_linux_watchdog(enabled: bool) -> bool:
    """systemd --user: таймер раз в 5 минут запускает программу; второй экземпляр сам завершится."""
    d = _systemd_dir()
    svc, tmr = os.path.join(d, "playboosted-watchdog.service"), os.path.join(d, "playboosted-watchdog.timer")
    try:
        if enabled:
            os.makedirs(d, exist_ok=True)
            with open(svc, "w", encoding="utf-8") as f:
                f.write(watchdog_service(_exec_line()))
            with open(tmr, "w", encoding="utf-8") as f:
                f.write("[Unit]\nDescription=PlayBoosted watchdog timer\n\n[Timer]\nOnBootSec=2min\n"
                        "OnUnitActiveSec=5min\n\n[Install]\nWantedBy=timers.target\n")
            # окно должно знать, на какой экран рисовать: передаём сеансу systemd переменные экрана
            disp = [v for v in ("DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY", "XDG_RUNTIME_DIR") if os.environ.get(v)]
            steps = [["daemon-reload"], ["enable", "--now", "playboosted-watchdog.timer"]]
            if disp:
                steps.insert(0, ["import-environment"] + disp)
            for cmd in steps:
                r = subprocess.run(["systemctl", "--user"] + cmd, capture_output=True, text=True, timeout=20)
                if r.returncode != 0:
                    log.warning("systemctl %s: %s", cmd, (r.stderr or r.stdout).strip())
                    if cmd[0] != "import-environment":
                        return False
            return True
        subprocess.run(["systemctl", "--user", "disable", "--now", "playboosted-watchdog.timer"],
                       capture_output=True, text=True, timeout=20)
        for f in (svc, tmr):
            if os.path.exists(f):
                os.remove(f)
        return True
    except Exception as e:  # noqa: BLE001
        log.warning("watchdog: %s", e)
        return False


def set_autostart(enabled: bool) -> bool:
    if sys.platform.startswith("linux"):
        return _set_linux_autostart(enabled)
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
    if sys.platform.startswith("linux"):
        return os.path.exists(_linux_autostart_path())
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
    if sys.platform.startswith("linux"):
        return _set_linux_watchdog(enabled)
    if sys.platform != "win32":
        return False
    flags = 0x08000000
    try:
        for old in (LEGACY_TASK, OLD_SHARED_TASK):
            subprocess.run(["schtasks", "/Delete", "/TN", old, "/F"], capture_output=True, text=True, creationflags=flags,
                           timeout=20)
        if enabled:
            from . import wintasks
            cmd = launch_command()                # от имени человека, в его сеансе (никогда в служебной сессии 0)
            protected = wintasks.frozen_protected()
            from .ui.elevate import is_admin
            return wintasks.create_task(
                TASK, wintasks.task_xml(cmd[0], subprocess.list2cmdline(cmd[1:]), wintasks.user_id(), every_min=5),
                os.path.dirname(sys.executable) if protected and is_admin() else None)
        else:
            subprocess.run(["schtasks", "/Delete", "/TN", TASK, "/F"], capture_output=True, text=True,
                           creationflags=flags, timeout=20)
            return True  # если задачи не было, это тоже нормально
    except Exception as e:  # noqa: BLE001
        log.warning("watchdog: %s", e)
        return False

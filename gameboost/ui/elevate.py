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
    if sys.platform.startswith("linux"):
        return _relaunch_pkexec()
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


def pkexec_command(argv: list[str], env: dict, frozen: bool, exe: str, home: str) -> list[str]:
    """Команда запуска от root через pkexec. Окружение передаём явно: иначе у root не будет доступа к экрану,
    а настройки читались бы из /root вместо домашней папки пользователя."""
    keep = ["DISPLAY", "XAUTHORITY", "WAYLAND_DISPLAY", "XDG_RUNTIME_DIR", "QT_QPA_PLATFORM", "LANG"]
    envs = [f"{k}={env[k]}" for k in keep if env.get(k)]
    envs += [f"HOME={home}", f"XDG_CONFIG_HOME={env.get('XDG_CONFIG_HOME') or os.path.join(home, '.config')}"]
    prog = [exe] if frozen else [exe, os.path.abspath(argv[0])]
    args = [a for a in argv[1:] if a != "--elevated"] + ["--elevated"]
    return ["pkexec", "env"] + envs + prog + args


def _relaunch_pkexec() -> bool:
    import shutil
    import subprocess
    if not shutil.which("pkexec"):
        return False
    cmd = pkexec_command(sys.argv, dict(os.environ), bool(getattr(sys, "frozen", False)), sys.executable,
                         os.path.expanduser("~"))
    try:
        from ..config import data_dir
        log = open(data_dir() / "elevated.log", "ab")
    except Exception:  # noqa: BLE001
        log = subprocess.DEVNULL
    try:
        proc = subprocess.Popen(cmd, start_new_session=True, stdout=log, stderr=log)
    except OSError:
        return False
    try:
        proc.wait(timeout=2.5)        # отказ в пароле / ошибка pkexec видны сразу; живой процесс = ждёт пароль или стартовал
    except subprocess.TimeoutExpired:
        return True
    return proc.returncode == 0

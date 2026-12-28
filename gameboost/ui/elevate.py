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


# ---------------------------------------------------------------- Windows: права один раз
# После первого согласия в UAC программа (уже с правами) создаёт задачу планировщика «запускать с наивысшими
# правами». Дальше обычный запуск (ярлык, автозагрузка) тихо перезапускает себя через эту задачу, без окна UAC.
LEGACY_ADMIN_TASK = "PlayBoostedAdmin"          # старое общее имя: запускало программу в сессии другого пользователя


def admin_task_name() -> str:
    from ..session import user_tag
    return f"PlayBoostedAdmin-{user_tag()}"


ADMIN_TASK = admin_task_name()


def current_user_ids() -> set[str]:
    """Как текущий пользователь может быть записан в задаче: SID, «КОМПЬЮТЕР\имя» или просто имя (в нижнем регистре)."""
    ids: set[str] = set()
    try:
        import getpass
        name = getpass.getuser()
        ids.add(name.lower())
        dom = os.environ.get("USERDOMAIN") or os.environ.get("COMPUTERNAME")
        if dom:
            ids.add(f"{dom}\\{name}".lower())
    except Exception:  # noqa: BLE001
        pass
    if sys.platform == "win32":
        try:
            import win32api
            import win32con
            import win32security
            tok = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
            sid = win32security.GetTokenInformation(tok, win32security.TokenUser)[0]
            ids.add(win32security.ConvertSidToStringSid(sid).lower())
        except Exception:  # noqa: BLE001
            pass
    return ids


def task_xml_user(xml: str) -> str:
    import re
    m = re.search(r"<UserId>(.*?)</UserId>", xml, re.S)
    return m.group(1).strip().lower() if m else ""
_NOWIN = 0x08000000


def _exe_and_args() -> tuple[str, list[str]]:
    if getattr(sys, "frozen", False):
        return sys.executable, []
    py = sys.executable
    pyw = os.path.join(os.path.dirname(py), "pythonw.exe")
    return (pyw if os.path.exists(pyw) else py), [os.path.abspath(sys.argv[0])]


def task_xml_command(xml: str) -> tuple[str, str]:
    """(Command, Arguments) из XML задачи планировщика."""
    import re
    cmd = re.search(r"<Command>(.*?)</Command>", xml, re.S)
    arg = re.search(r"<Arguments>(.*?)</Arguments>", xml, re.S)
    unq = lambda t: t.replace("&quot;", '"').replace("&amp;", "&").strip().strip('"')   # noqa: E731
    return (unq(cmd.group(1)) if cmd else "", unq(arg.group(1)) if arg else "")


def protected() -> bool:
    """Программа стоит в Program Files: обычная программа её не подменит, поэтому запуск с правами без вопросов безопасен."""
    from .. import wintasks
    return wintasks.frozen_protected()


def _task_query() -> str:
    import subprocess
    try:
        r = subprocess.run(["schtasks", "/Query", "/TN", ADMIN_TASK, "/XML"], capture_output=True, text=True,
                           creationflags=_NOWIN, timeout=10)
        return r.stdout if r.returncode == 0 else ""
    except Exception:  # noqa: BLE001
        return ""


def admin_task_ok() -> bool:
    """Задача есть, запускает именно эту копию программы, и папку этой копии нельзя подменить."""
    if sys.platform != "win32" or not protected():
        return False
    xml = _task_query()
    if not xml:
        return False
    cmd, args = task_xml_command(xml)
    exe, extra = _exe_and_args()
    same = os.path.normcase(os.path.abspath(cmd)) == os.path.normcase(os.path.abspath(exe))
    owner = task_xml_user(xml)
    mine = not owner or owner in current_user_ids()      # задача должна запускать программу от МОЕГО имени
    return same and mine and all(a in args for a in extra)


def ensure_admin_task() -> bool:
    """Вызывается в копии с правами: создаёт или обновляет задачу (путь к программе мог смениться)."""
    if sys.platform != "win32" or not is_admin():
        return False
    from .. import wintasks
    if not protected():                          # из общей папки файл мог бы подменить кто угодно и получить права
        delete_admin_task()
        return False
    if admin_task_ok() and "<StopIfGoingOnBatteries>false" in _task_query():
        return False
    import subprocess
    exe, extra = _exe_and_args()
    try:                                        # старая общая задача мешала второму пользователю: убираем
        subprocess.run(["schtasks", "/Delete", "/TN", LEGACY_ADMIN_TASK, "/F"], capture_output=True, text=True,
                       creationflags=_NOWIN, timeout=10)
    except Exception:  # noqa: BLE001
        pass
    try:
        xml = wintasks.task_xml(exe, subprocess.list2cmdline(extra + ["--elevated"]), wintasks.user_id(), highest=True)
        return wintasks.create_task(ADMIN_TASK, xml, os.path.dirname(exe))
    except Exception:  # noqa: BLE001
        return False


def run_admin_task(minimized: bool = False) -> bool:
    if sys.platform != "win32":
        return False
    import subprocess
    try:
        from ..config import data_dir
        (data_dir() / "elevate_minimized.flag").write_text("1" if minimized else "0", encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    try:
        r = subprocess.run(["schtasks", "/Run", "/TN", ADMIN_TASK], capture_output=True, text=True,
                           creationflags=_NOWIN, timeout=10)
        return r.returncode == 0
    except Exception:  # noqa: BLE001
        return False


def take_minimized_flag() -> bool:
    """Копия, запущенная задачей: нужно ли стартовать свёрнутой (как просили при обычном запуске)."""
    try:
        from ..config import data_dir
        f = data_dir() / "elevate_minimized.flag"
        v = f.read_text(encoding="utf-8").strip() == "1"
        f.unlink()
        return v
    except Exception:  # noqa: BLE001
        return False


def delete_admin_task() -> None:
    if sys.platform != "win32":
        return
    import subprocess
    for name in (ADMIN_TASK, LEGACY_ADMIN_TASK):
        try:
            subprocess.run(["schtasks", "/Delete", "/TN", name, "/F"], capture_output=True, text=True,
                           creationflags=_NOWIN, timeout=10)
        except Exception:  # noqa: BLE001
            pass


def relaunch_as_admin() -> bool:
    """Новая копия с правами. Windows: через задачу без вопросов, если она уже есть; иначе один раз UAC."""
    if sys.platform.startswith("linux"):
        return _relaunch_pkexec()
    if sys.platform != "win32":
        return False
    if admin_task_ok() and run_admin_task():
        return True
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
    if shutil.which("xhost") and os.environ.get("DISPLAY"):
        try:                             # разрешаем root рисовать на нашем экране (нужно под Wayland/XWayland)
            subprocess.run(["xhost", "+si:localuser:root"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=5)
        except (OSError, subprocess.SubprocessError):
            pass
    # pkexec отменяет запрос пароля, если умер вызвавший его процесс. Поэтому запускаем через отдельную
    # оболочку-посредника, а старая копия программы НЕ закрывается сама: её попросит выйти новая копия.
    try:
        subprocess.Popen(["sh", "-c", '"$@"; rc=$?; exit $rc', "sh"] + cmd, start_new_session=True,
                         stdin=subprocess.DEVNULL, stdout=log, stderr=log)
        return True
    except OSError:
        return False

"""Windows: задачи планировщика через XML и проверка, что папку программы не может изменить обычная программа.

Простое `schtasks /Create /SC …` ставит условия по умолчанию: от батареи не запускать, при отключении от сети
остановить, через 3 дня остановить. Для программы, которая живёт в трее ноутбука, это не годится, поэтому задача
описывается целиком.
"""
from __future__ import annotations

import logging
import os
import subprocess
import sys
from xml.sax.saxutils import escape

from .safeenv import program_files, sysexe

log = logging.getLogger("gameboost.tasks")
_NOWIN = 0x08000000


def schtasks(*args: str, timeout: int = 20) -> subprocess.CompletedProcess:
    """schtasks отвечает в кодировке консоли, на русской Windows это не кодировка программ: буква «Ш» в слове «ОШИБКА»
    роняла разбор ответа. Нечитаемые буквы просто заменяем."""
    return subprocess.run([sysexe("schtasks"), *args], capture_output=True, text=True, errors="replace",
                          creationflags=_NOWIN if sys.platform == "win32" else 0, timeout=timeout)


def user_id() -> str:
    """SID текущего пользователя, а если не узнать, «КОМПЬЮТЕР\\имя»."""
    try:
        import win32api
        import win32con
        import win32security
        tok = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
        return win32security.ConvertSidToStringSid(win32security.GetTokenInformation(tok, win32security.TokenUser)[0])
    except Exception:  # noqa: BLE001
        import getpass
        dom = os.environ.get("USERDOMAIN") or os.environ.get("COMPUTERNAME") or "."
        return f"{dom}\\{getpass.getuser()}"


def task_xml(command: str, arguments: str, user: str, highest: bool = False, every_min: int = 0) -> str:
    """every_min=0: задача без расписания, запускается только по команде."""
    trigger = ""
    if every_min:
        trigger = (f"<TimeTrigger><Repetition><Interval>PT{int(every_min)}M</Interval></Repetition>"
                   "<StartBoundary>2020-01-01T00:00:00</StartBoundary><Enabled>true</Enabled></TimeTrigger>")
    level = "HighestAvailable" if highest else "LeastPrivilege"
    return ('<?xml version="1.0" encoding="UTF-16"?>\n'
            '<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">'
            f"<Triggers>{trigger}</Triggers>"
            f'<Principals><Principal id="Author"><UserId>{escape(user)}</UserId>'
            f"<LogonType>InteractiveToken</LogonType><RunLevel>{level}</RunLevel></Principal></Principals>"
            "<Settings><MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>"
            "<DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>"
            "<StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>"
            "<AllowHardTerminate>true</AllowHardTerminate><AllowStartOnDemand>true</AllowStartOnDemand>"
            "<Enabled>true</Enabled><ExecutionTimeLimit>PT0S</ExecutionTimeLimit></Settings>"
            f'<Actions Context="Author"><Exec><Command>{escape(command)}</Command>'
            f"<Arguments>{escape(arguments)}</Arguments></Exec></Actions></Task>")


def create_task(name: str, xml: str, folder: str | None = None) -> bool:
    """folder — где держать временный файл. Копия с правами кладёт его в защищённую папку: из общей временной его
    могли бы подменить между записью и чтением."""
    import tempfile
    fd, path = tempfile.mkstemp(suffix=".xml", dir=folder)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(xml.encode("utf-16"))
        r = schtasks("/Create", "/TN", name, "/XML", path, "/F")
        if r.returncode != 0:
            log.warning("schtasks: %s", (r.stderr or r.stdout or "").strip())
        return r.returncode == 0
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


# ---------------------------------------------------------------- защищённая папка
# кто и так имеет полные права: система, администраторы, установщик Windows
TRUSTED = {"S-1-5-18", "S-1-5-32-544", "S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464"}
INHERIT_ONLY = 0x08
# запись, дозапись, удаление вложенного, удаление, смена прав и владельца, полные права
WRITE_MASK = 0x2 | 0x4 | 0x40 | 0x00010000 | 0x00040000 | 0x00080000 | 0x10000000 | 0x40000000


def aces_are_safe(aces) -> bool:
    """aces: (тип, флаги, маска, SID). True, если менять файл могут только система и администраторы."""
    return not any(kind == 0 and not flags & INHERIT_ONLY and mask & WRITE_MASK and sid not in TRUSTED
                   for kind, flags, mask, sid in aces)


def _aces(path: str):
    import win32security
    sd = win32security.GetNamedSecurityInfo(path, win32security.SE_FILE_OBJECT, win32security.DACL_SECURITY_INFORMATION |
                                            win32security.OWNER_SECURITY_INFORMATION)
    out = [(0, 0, 0x00040000, win32security.ConvertSidToStringSid(sd.GetSecurityDescriptorOwner()))]   # владелец меняет права
    dacl = sd.GetSecurityDescriptorDacl()
    if dacl is None:                                   # прав нет вообще: доступно всем
        return [(0, 0, 0x10000000, "S-1-1-0")]
    for i in range(dacl.GetAceCount()):
        (kind, flags), mask, sid = dacl.GetAce(i)[:3]
        out.append((kind, flags, mask & 0xFFFFFFFF, win32security.ConvertSidToStringSid(sid)))
    return out


def _program_dirs() -> list[str]:
    """Настоящие Program Files: спрашиваем Windows, а не переменные окружения (их пользователь может подменить)."""
    return program_files()


def is_protected(exe: str, roots=None, aces=None) -> bool:
    """Программа лежит в Program Files, и ни её, ни её папки не может изменить обычная программа."""
    import ntpath
    try:
        exe = ntpath.normpath(exe)
        aces = aces or _aces
        for root in (_program_dirs() if roots is None else roots):
            root = ntpath.normpath(root)
            if not exe.lower().startswith(root.lower() + "\\"):
                continue
            p = exe
            while p.lower() != root.lower():
                if not aces_are_safe(aces(p)):
                    log.info("папка программы доступна для записи: %s", p)
                    return False
                p = ntpath.dirname(p)
            return True
    except Exception as e:  # noqa: BLE001
        log.warning("проверка папки программы: %s", e)
    return False


def frozen_protected() -> bool:
    return sys.platform == "win32" and bool(getattr(sys, "frozen", False)) and is_protected(sys.executable)

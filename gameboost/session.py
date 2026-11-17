"""Активна ли сессия, в которой работает программа.

На одном компьютере может быть несколько учётных записей (быстрое переключение пользователей, удалённый рабочий
стол). Питание, разгон и кулер общие на весь компьютер, поэтому управлять ими должна только копия программы в
активной, незаблокированной сессии. Копия в заблокированной или фоновой сессии ставит себя на паузу.

Windows: WTSQuerySessionInformation(WTSSessionInfoEx) — состояние сессии (WTSActive) и признак блокировки.
Linux: loginctl — Active=yes и LockedHint=no для текущей сессии.
"""
from __future__ import annotations

import getpass
import logging
import os
import re
import subprocess
import sys
import time

log = logging.getLogger("gameboost.session")

WTS_ACTIVE = 0
WTS_SESSIONSTATE_LOCK = 0x0
WTS_SESSIONSTATE_UNLOCK = 0x1
WTS_SESSION_INFO_EX = 25


def user_tag() -> str:
    """Короткое имя текущего пользователя для имён задач планировщика и канала «уже запущено» (свои у каждого)."""
    try:
        name = getpass.getuser()
    except Exception:  # noqa: BLE001
        name = os.environ.get("USERNAME") or os.environ.get("USER") or "user"
    tag = re.sub(r"[^A-Za-z0-9_.-]", "_", name).strip("._")
    if tag != name or not tag:
        # кириллица, пробелы и т.п.: добавляем отпечаток настоящего имени, чтобы «Мама» и «Папа» не совпали
        import hashlib
        digest = hashlib.sha1(name.encode("utf-8")).hexdigest()[:8]
        tag = f"{tag[:30]}-{digest}" if tag.strip("_") else f"u-{digest}"
    return tag[:40]


def own_session_id() -> int | None:
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        sid = ctypes.c_ulong(0)
        if ctypes.windll.kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(sid)):
            return int(sid.value)
    except Exception:  # noqa: BLE001
        pass
    return None


def _win_state(session_id: int) -> tuple[bool, bool] | None:
    """(сессия активна, заблокирована) или None, если Windows не ответила."""
    import ctypes
    from ctypes import wintypes

    class LEVEL1(ctypes.Structure):
        _fields_ = [("SessionId", wintypes.ULONG), ("SessionState", ctypes.c_int), ("SessionFlags", wintypes.LONG),
                    ("WinStationName", wintypes.WCHAR * 33), ("UserName", wintypes.WCHAR * 21),
                    ("DomainName", wintypes.WCHAR * 18), ("LogonTime", ctypes.c_longlong),
                    ("ConnectTime", ctypes.c_longlong), ("DisconnectTime", ctypes.c_longlong),
                    ("LastInputTime", ctypes.c_longlong), ("CurrentTime", ctypes.c_longlong),
                    ("IncomingBytes", wintypes.DWORD), ("OutgoingBytes", wintypes.DWORD),
                    ("IncomingFrames", wintypes.DWORD), ("OutgoingFrames", wintypes.DWORD),
                    ("IncomingCompressedBytes", wintypes.DWORD), ("OutgoingCompressedBytes", wintypes.DWORD)]

    class INFOEX(ctypes.Structure):
        _fields_ = [("Level", wintypes.DWORD), ("Data", LEVEL1)]

    wts = ctypes.windll.wtsapi32
    buf = ctypes.c_void_p()
    n = wintypes.DWORD(0)
    if not wts.WTSQuerySessionInformationW(None, wintypes.DWORD(session_id), WTS_SESSION_INFO_EX,
                                           ctypes.byref(buf), ctypes.byref(n)):
        return None
    try:
        info = ctypes.cast(buf, ctypes.POINTER(INFOEX)).contents.Data
        return info.SessionState == WTS_ACTIVE, info.SessionFlags == WTS_SESSIONSTATE_LOCK
    finally:
        wts.WTSFreeMemory(buf)


def parse_loginctl(text: str) -> tuple[bool, bool] | None:
    """(активна, заблокирована) из вывода `loginctl show-session ... -p Active -p LockedHint`."""
    vals = dict(line.split("=", 1) for line in text.splitlines() if "=" in line)
    if "Active" not in vals:
        return None
    return vals["Active"].strip() == "yes", vals.get("LockedHint", "no").strip() == "yes"


def _linux_state() -> tuple[bool, bool] | None:
    sid = os.environ.get("XDG_SESSION_ID")
    if not sid:
        return None                                  # запуск не из графического сеанса: считаем активным
    try:
        r = subprocess.run(["loginctl", "show-session", sid, "-p", "Active", "-p", "LockedHint"],
                           capture_output=True, text=True, timeout=3)
    except (OSError, subprocess.SubprocessError):
        return None
    return parse_loginctl(r.stdout) if r.returncode == 0 else None


class SessionWatch:
    """Опрашивает состояние не чаще раза в 2 с. Если узнать не удалось, считаем сессию активной (как раньше)."""

    def __init__(self, probe=None, interval: float = 2.0, clock=time.monotonic):
        self._probe = probe
        self.interval = interval
        self.clock = clock
        self._at = -1e9
        self._active = True
        self.reason = ""                             # "locked" | "background" | ""

    def _query(self) -> tuple[bool, bool] | None:
        if self._probe is not None:
            return self._probe()
        try:
            if sys.platform == "win32":
                sid = own_session_id()
                return _win_state(sid) if sid is not None else None
            if sys.platform.startswith("linux"):
                return _linux_state()
        except Exception:  # noqa: BLE001
            log.debug("session state", exc_info=True)
        return None

    def active(self) -> bool:
        now = self.clock()
        if now - self._at < self.interval:
            return self._active
        self._at = now
        st = self._query()
        if st is None:
            self._active, self.reason = True, ""
        else:
            on, locked = st
            self._active = on and not locked
            self.reason = "" if self._active else ("locked" if locked else "background")
        return self._active

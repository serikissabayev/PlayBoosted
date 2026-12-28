"""Умный режим: решения, которые программа принимает сама.

  * батарея на исходе — игры в сбалансированный режим;
  * сбой драйвера видеокарты или вылет игры при разгоне — разгон для этой игры ступенью ниже;
  * в игре жарко — кулер на максимум.
Здесь только логика и чтение системы; что применять, решает engine.
"""
from __future__ import annotations

import logging
import re
import subprocess
import sys

log = logging.getLogger("gameboost.smart")

LOW_BATTERY = 20         # % заряда, ниже которого в игре от батареи включается сбалансированный режим
STEP_DOWN_C = 83         # при разгоне: с этой температуры ступень ниже (до предохранителя 87°C)
FAN_BOOST_C = 80         # в игре: с этой температуры кулер на максимум (если человек оставил «Авто»)
FAN_CALM_C = 72          # ...и обратно в «Авто», когда остыло до этой

def _base(exe: str) -> str:
    return re.split(r"[\\/]", exe or "")[-1].lower()


def battery() -> tuple[bool, int] | None:
    """(от сети?, процент) или None, если батареи нет."""
    try:
        import psutil
        b = psutil.sensors_battery()
    except Exception:  # noqa: BLE001
        return None
    if b is None or b.percent is None:
        return None
    return bool(b.power_plugged), int(b.percent)


def low_battery(bat: tuple[bool, int] | None) -> bool:
    return bat is not None and not bat[0] and bat[1] < LOW_BATTERY


# --- сбои драйвера и вылеты игр ---
def _win_events(log_name: str, xpath: str) -> list[str]:
    try:
        import win32evtlog
    except Exception:  # noqa: BLE001
        return []
    out: list[str] = []
    try:
        h = win32evtlog.EvtQuery(log_name, win32evtlog.EvtQueryReverseDirection, xpath)
        while True:
            evs = win32evtlog.EvtNext(h, 20)
            if not evs:
                break
            for e in evs:
                out.append(win32evtlog.EvtRender(e, win32evtlog.EvtRenderEventXml))
    except Exception:  # noqa: BLE001  (нет событий тоже бросает исключение)
        pass
    return out


def driver_reset_since(seconds: float) -> bool:
    """Был ли сбой/перезапуск драйвера видеокарты за последние N секунд."""
    ms = int(max(1, seconds) * 1000)
    if sys.platform == "win32":
        q = ("*[System[(Provider[@Name='nvlddmkm'] and (EventID=13 or EventID=14 or EventID=153)) "
             f"or (Provider[@Name='Display'] and EventID=4101)] and System[TimeCreated[timediff(@SystemTime) <= {ms}]]]")
        return bool(_win_events("System", q))
    if sys.platform.startswith("linux"):
        try:
            r = subprocess.run(["journalctl", "-k", "--since", f"-{int(seconds)}s", "-o", "cat", "--no-pager",
                                "-g", "NVRM: Xid|amdgpu.*(ring .* timeout|GPU reset)"],
                               capture_output=True, text=True, timeout=5)
            return r.returncode == 0 and bool(r.stdout.strip())
        except (OSError, subprocess.SubprocessError):
            return False
    return False


def app_crashed_since(seconds: float, exe: str) -> bool:
    """Windows: упала или зависла ли игра (журнал «Application Error»/«Application Hang») за последние N секунд."""
    if sys.platform != "win32" or not exe:
        return False
    name = _base(exe)
    ms = int(max(1, seconds) * 1000)
    q = ("*[System[(Provider[@Name='Application Error'] and EventID=1000) or "
         f"(Provider[@Name='Application Hang'] and EventID=1002)] and System[TimeCreated[timediff(@SystemTime) <= {ms}]]]")
    return any(name in x.lower() for x in _win_events("Application", q))


__all__ = ["battery", "low_battery", "driver_reset_since", "app_crashed_since"]

"""Умный режим: решения, которые программа принимает сама.

  * лёгкая или тяжёлая игра — по мощности видеокарты (доля от её лимита) и занятой видеопамяти, а для известных
    игр по готовым спискам;
  * батарея на исходе — всё в экономный режим;
  * сбой драйвера видеокарты или вылет игры при разгоне — разгон для этой игры ступенью ниже;
  * ограничение частоты видеокарты для лёгких игр подстраивается под частоту кадров и экрана.
Здесь только логика и чтение системы; что применять, решает engine.
"""
from __future__ import annotations

import logging
import os
import re
import statistics
import subprocess
import sys
import time

log = logging.getLogger("gameboost.smart")

# --- готовые списки (имя файла игры в нижнем регистре или кусок пути) ---
LIGHT_EXES = {
    "robloxplayerbeta.exe", "minecraft.windows.exe", "terraria.exe", "stardew valley.exe", "stardewvalley.exe",
    "among us.exe", "hollow_knight.exe", "celeste.exe", "undertale.exe", "deltarune.exe", "factorio.exe",
    "vampire survivors.exe", "balatro.exe", "dontstarve_steam.exe", "dontstarve_steam_x64.exe", "isaac-ng.exe",
    "hades.exe", "slay the spire.exe", "rimworldwin64.exe", "dead cells.exe", "fall guys.exe", "geometrydash.exe",
}
LIGHT_PATH_PARTS = (".minecraft", "\\minecraft", "/minecraft", "minecraft launcher", "tlauncher", "prismlauncher",
                    "multimc", "roblox")
# соревновательные: игроки специально гонят максимум кадров, такие игры никогда не считаем лёгкими
COMPETITIVE_EXES = {
    "osu!.exe", "cs2.exe", "csgo.exe", "valorant-win64-shipping.exe", "r5apex.exe", "r5apex_dx12.exe",
    "fortniteclient-win64-shipping.exe", "overwatch.exe", "rainbowsix.exe", "rainbowsix_vulkan.exe", "dota2.exe",
    "league of legends.exe", "deadlock.exe", "rocketleague.exe", "quakechampions.exe", "thefinals.exe",
    "marvel-win64-shipping.exe", "cod.exe", "pubg-win64-shipping.exe", "tslgame.exe",
}

# --- пороги классификации ---
WARMUP_SEC = 30          # первые секунды игры (загрузка, меню) не считаем
OBSERVE_SEC = 60         # сколько наблюдать после разогрева
LIGHT_POWER = 0.45       # видеокарта тратит меньше 45% своего лимита мощности...
LIGHT_VRAM_MB = 2500     # ...и игра занимает меньше 2,5 ГБ видеопамяти -> лёгкая
HEAVY_POWER = 0.60       # больше 60% лимита мощности...
HEAVY_VRAM_MB = 4000     # ...или больше 4 ГБ видеопамяти -> тяжёлая

LOW_BATTERY = 20         # % заряда, ниже которого от батареи всё экономно
STEP_DOWN_C = 83         # при разгоне: с этой температуры ступень ниже (до предохранителя 87°C)
FAN_BOOST_C = 80         # в тяжёлой игре: с этой температуры кулер на максимум (если человек оставил «Авто»)
FAN_CALM_C = 72          # ...и обратно в «Авто», когда остыло до этой

# --- ограничение частоты видеокарты для лёгких игр (доля от максимальной) ---
CAP_START = 60
CAP_MIN = 40
CAP_MAX = 100
CAP_STEP = 10


def _base(exe: str) -> str:
    return re.split(r"[\\/]", exe or "")[-1].lower()


def known_class(exe: str, proc: str = "") -> str:
    """'light' | 'competitive' | '' по готовым спискам."""
    name = _base(exe) or (proc or "").lower()
    if name in COMPETITIVE_EXES:
        return "competitive"
    if name in LIGHT_EXES:
        return "light"
    low = (exe or "").lower()
    if name in ("javaw.exe", "java.exe", "java") and any(p in low for p in LIGHT_PATH_PARTS):
        return "light"                                    # Minecraft Java: распознаём по папке
    if any(p in low for p in ("roblox",)) and name.startswith("roblox"):
        return "light"
    return ""


class Observation:
    """Замеры одной игры: доля мощности видеокарты и видеопамять процесса."""

    def __init__(self, started: float):
        self.started = started
        self.power: list[float] = []
        self.vram_mb: list[float] = []

    def add(self, now: float, power_ratio: float | None, vram_mb: float | None) -> None:
        if now - self.started < WARMUP_SEC:
            return
        if power_ratio is not None and 0 <= power_ratio <= 2:
            self.power.append(power_ratio)
        if vram_mb is not None and vram_mb >= 0:
            self.vram_mb.append(vram_mb)

    def ready(self, now: float) -> bool:
        return now - self.started >= WARMUP_SEC + OBSERVE_SEC and (len(self.power) >= 5 or len(self.vram_mb) >= 5)

    def verdict(self) -> str:
        """'light' | 'heavy' | '' (неясно — ничего не меняем)."""
        p = statistics.median(self.power) if len(self.power) >= 5 else None
        v = max(self.vram_mb) if len(self.vram_mb) >= 3 else None
        if p is None and v is None:
            return ""
        if (p is not None and p >= HEAVY_POWER) or (v is not None and v >= HEAVY_VRAM_MB):
            return "heavy"
        light_p = p is None or p < LIGHT_POWER
        light_v = v is None or v < LIGHT_VRAM_MB
        if light_p and light_v and (p is not None):       # одной видеопамяти мало: нужна и мощность
            return "light"
        return ""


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


def next_cap(cap: int, fps: float | None, refresh: float | None) -> int:
    """Подстройка ограничения частоты: кадров меньше частоты экрана — отпускаем, сильно больше — зажимаем."""
    if not fps or not refresh or refresh < 20:
        return cap
    if fps < refresh * 0.95:
        return min(CAP_MAX, cap + CAP_STEP)
    if fps > refresh * 1.35:
        return max(CAP_MIN, cap - CAP_STEP)
    return cap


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


def refresh_rate() -> float | None:
    """Частота основного экрана (Гц). Вызывать из потока интерфейса."""
    try:
        from PySide6.QtGui import QGuiApplication
        s = QGuiApplication.primaryScreen()
        return float(s.refreshRate()) if s is not None else None
    except Exception:  # noqa: BLE001
        return None


def now_wall() -> float:
    return time.time()


__all__ = ["known_class", "Observation", "battery", "low_battery", "next_cap", "driver_reset_since",
           "app_crashed_since", "refresh_rate", "os"]

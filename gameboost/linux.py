"""Помощники для Linux (Ubuntu и др.): пути Wine/Proton, чтение sysfs, мощность батареи, температуры.
Все функции безопасны на любой ОС: чего нет, того просто нет (None / пусто)."""
from __future__ import annotations

import glob
import os
import re
import sys
import time

IS_LINUX = sys.platform.startswith("linux")


def read_text(path: str) -> str | None:
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            return f.read().strip()
    except OSError:
        return None


def read_num(path: str) -> float | None:
    t = read_text(path)
    try:
        return float(t) if t is not None else None
    except ValueError:
        return None


# ---------------------------------------------------------------- Wine / Proton
def wine_path_to_unix(p: str) -> str:
    """'Z:\\home\\u\\game\\a.exe' -> '/home/u/game/a.exe'. Диски кроме Z: оставляем как есть."""
    if len(p) > 2 and p[1] == ":" and p[0].upper() == "Z":
        return p[2:].replace("\\", "/")
    return p


def is_wine_loader(exe: str) -> bool:
    b = os.path.basename(exe).lower()
    return b.startswith("wine") and ("preloader" in b or b in ("wine", "wine64", "wine-preloader"))


def real_exe(exe: str, cmdline: list[str] | None) -> str:
    """Для игр под Wine/Proton настоящий exe лежит в командной строке, а psutil показывает загрузчик wine."""
    if exe and not is_wine_loader(exe):
        return exe
    if not cmdline:
        return exe
    first = cmdline[0]
    if first.lower().endswith(".exe"):
        return wine_path_to_unix(first)
    return exe


# ---------------------------------------------------------------- Steam и игровые папки
def steam_roots_linux() -> list[str]:
    home = os.path.expanduser("~")
    cands = [os.path.join(home, ".steam", "steam"), os.path.join(home, ".steam", "root"),
             os.path.join(home, ".local", "share", "Steam"),
             os.path.join(home, ".var", "app", "com.valvesoftware.Steam", ".local", "share", "Steam"),
             os.path.join(home, "snap", "steam", "common", ".local", "share", "Steam")]
    out, seen = [], set()
    for c in cands:
        if os.path.isdir(c):
            real = os.path.realpath(c)
            if real not in seen:
                seen.add(real)
                out.append(real)
    return out


def common_roots_linux() -> list[str]:
    home = os.path.expanduser("~")
    names = ["Games", "games", "Игры", "GOG Games", os.path.join("Games", "Heroic"), os.path.join("Games", "Lutris")]
    return [p for p in (os.path.join(home, n) for n in names) if os.path.isdir(p)]


def is_elf(path: str) -> bool:
    try:
        with open(path, "rb") as f:
            return f.read(4) == b"\x7fELF"
    except OSError:
        return False


# ---------------------------------------------------------------- батарея и температуры
def battery_watts(base: str = "/sys/class/power_supply") -> tuple[float | None, bool | None]:
    """(ватты, заряжается). Берём power_now (мкВт) или ток*напряжение."""
    for d in sorted(glob.glob(os.path.join(base, "BAT*"))):
        status = (read_text(os.path.join(d, "status")) or "").lower()
        p = read_num(os.path.join(d, "power_now"))
        if p is None:
            i, v = read_num(os.path.join(d, "current_now")), read_num(os.path.join(d, "voltage_now"))
            p = i * v / 1e6 if i is not None and v is not None else None   # мкА * мкВ / 1e6 = мкВт
        if p is None or p <= 0:
            continue
        if status.startswith("discharg"):
            return p / 1e6, False
        if status.startswith("charg"):
            return p / 1e6, True
    return None, None


def cpu_temp() -> float | None:
    try:
        import psutil
        temps = psutil.sensors_temperatures()
    except Exception:  # noqa: BLE001
        return None
    best = None
    for chip in ("coretemp", "k10temp", "zenpower", "cpu_thermal", "acpitz"):
        for t in temps.get(chip, []):
            label = (t.label or "").lower()
            if label.startswith(("package", "tctl", "tdie")):
                return t.current
            if best is None:
                best = t.current
        if best is not None:
            return best
    return None


class RaplMeter:
    """Мощность процессора по счётчику Intel/AMD RAPL (энергия в мкДж). Часто требует root, тогда None."""

    def __init__(self, base: str = "/sys/class/powercap"):
        self.path = None
        for p in sorted(glob.glob(os.path.join(base, "*rapl*:0", "energy_uj"))):
            if read_num(p) is not None:
                self.path = p
                break
        self._last: tuple[float, float] | None = None

    def watts(self, now: float | None = None) -> float | None:
        if not self.path:
            return None
        e = read_num(self.path)
        t = time.monotonic() if now is None else now
        if e is None:
            return None
        last, self._last = self._last, (e, t)
        if not last or t <= last[1] or e < last[0]:
            return None
        return (e - last[0]) / 1e6 / (t - last[1])


# ---------------------------------------------------------------- AMD GPU через sysfs
def _amd_cards(base: str) -> list[str]:
    out = []
    for d in sorted(glob.glob(os.path.join(base, "card[0-9]*", "device"))):
        if (read_text(os.path.join(d, "vendor")) or "").lower() == "0x1002":
            out.append(d)
    return out


def _dpm_current(path: str) -> float | None:
    t = read_text(path)
    if not t:
        return None
    for line in t.splitlines():
        if line.rstrip().endswith("*"):
            m = re.search(r"(\d+)\s*Mhz", line, re.I)
            if m:
                return float(m.group(1))
    return None


def _dpm_max(path: str) -> float | None:
    t = read_text(path) or ""
    vals = [float(x) for x in re.findall(r"(\d+)\s*Mhz", t, re.I)]
    return max(vals) if vals else None


def read_amd_gpu(base: str = "/sys/class/drm") -> dict | None:
    cards = _amd_cards(base)
    if not cards:
        return None
    d = cards[0]
    hw = glob.glob(os.path.join(d, "hwmon", "hwmon*"))
    h = hw[0] if hw else ""
    temp = read_num(os.path.join(h, "temp1_input")) if h else None
    power = read_num(os.path.join(h, "power1_average")) or read_num(os.path.join(h, "power1_input")) if h else None
    plimit = read_num(os.path.join(h, "power1_cap")) if h else None
    vu, vt = read_num(os.path.join(d, "mem_info_vram_used")), read_num(os.path.join(d, "mem_info_vram_total"))
    return {"name": read_text(os.path.join(d, "product_name")) or "AMD GPU",
            "temp": temp / 1000 if temp is not None else None,
            "util": read_num(os.path.join(d, "gpu_busy_percent")),
            "clock": _dpm_current(os.path.join(d, "pp_dpm_sclk")),
            "clock_max": _dpm_max(os.path.join(d, "pp_dpm_sclk")),
            "power": power / 1e6 if power is not None else None,
            "power_limit": plimit / 1e6 if plimit is not None else None,
            "mem_used": vu / 1048576 if vu is not None else None,
            "mem_total": vt / 1048576 if vt is not None else None,
            "mem_clock": _dpm_current(os.path.join(d, "pp_dpm_mclk"))}


def amd_gpu_name(base: str = "/sys/class/drm") -> str:
    cards = _amd_cards(base)
    return (read_text(os.path.join(cards[0], "product_name")) or "AMD Radeon") if cards else ""


# ---------------------------------------------------------------- DRM fdinfo: нагрузка GPU по процессам (AMD, Intel)
def parse_fdinfo(text: str) -> tuple[str, int] | None:
    """(client-id, суммарные наносекунды 3D/gfx-движка) из /proc/PID/fdinfo/N, либо None."""
    if "drm-driver" not in text:
        return None
    cid, ns = "", 0
    for line in text.splitlines():
        k, _, v = line.partition(":")
        v = v.strip()
        if k == "drm-client-id":
            cid = v
        elif k in ("drm-engine-gfx", "drm-engine-render"):
            m = re.match(r"(\d+)", v)
            if m:
                ns += int(m.group(1))
    return (cid, ns) if cid else None


class DrmFdinfoSampler:
    def __init__(self, proc: str = "/proc"):
        self.proc = proc
        self._last: dict[tuple[int, str], int] = {}
        self._t = 0.0

    def sample(self, now: float | None = None) -> dict[int, float]:
        now = time.monotonic() if now is None else now
        cur: dict[tuple[int, str], int] = {}
        for pd in glob.glob(os.path.join(self.proc, "[0-9]*")):
            pid = int(os.path.basename(pd))
            for fd in glob.glob(os.path.join(pd, "fdinfo", "*")):
                t = read_text(fd)
                r = parse_fdinfo(t) if t else None
                if r:
                    cur[(pid, r[0])] = r[1]
        out: dict[int, float] = {}
        dt = now - self._t
        if self._last and dt > 0:
            for key, ns in cur.items():
                prev = self._last.get(key)
                if prev is not None and ns >= prev:
                    out[key[0]] = min(100.0, out.get(key[0], 0.0) + (ns - prev) / (dt * 1e9) * 100.0)
        self._last, self._t = cur, now
        return out

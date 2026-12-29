"""Датчики для вкладки «Монитор»: видеокарта любой фирмы (gpuinfo.py), CPU (загрузка/частота), батарея, а также
температура и ватты CPU, если система их отдаёт. Всё необязательное: чего нет, того просто нет (None)."""
from __future__ import annotations

import ctypes
import json
import logging
import os
import shutil
import subprocess
import sys
import threading
import time
from collections import deque

from .safeenv import sysexe

log = logging.getLogger("gameboost.sensors")
NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


def _num(s):
    try:
        return float(str(s).strip())
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------------ GPU
GPU_FIELDS = "name,temperature.gpu,utilization.gpu,clocks.gr,clocks.max.gr,power.draw,power.limit,memory.used,memory.total,clocks.mem"


def parse_nvidia_smi(text: str) -> dict | None:
    """Первая строка CSV без заголовка и без единиц. «[N/A]» превращается в None."""
    for line in text.splitlines():
        parts = [x.strip() for x in line.split(",")]
        if len(parts) >= 9:
            v = [_num(x) for x in parts[1:9]]
            mem_clock = _num(parts[9]) if len(parts) > 9 else None
            return {"name": parts[0], "temp": v[0], "util": v[1], "clock": v[2], "clock_max": v[3],
                    "power": v[4], "power_limit": v[5], "mem_used": v[6], "mem_total": v[7],
                    "mem_clock": mem_clock}
    return None


def find_nvidia_smi() -> str | None:
    """Windows: только системные папки. В PATH чужой файл с таким именем мог бы запуститься с нашими правами."""
    if sys.platform != "win32":
        return shutil.which("nvidia-smi")
    from .safeenv import program_files
    for c in [sysexe("nvidia-smi")] + [os.path.join(d, "NVIDIA Corporation", "NVSMI", "nvidia-smi.exe")
                                       for d in program_files()]:
        if os.path.exists(c):
            return c
    return None


def read_gpu(exe: str | None) -> dict | None:
    if not exe:
        if sys.platform.startswith("linux"):
            from . import linux
            return linux.read_amd_gpu()
        return None
    try:
        r = subprocess.run([exe, f"--query-gpu={GPU_FIELDS}", "--format=csv,noheader,nounits"],
                           capture_output=True, text=True, timeout=5, creationflags=NO_WINDOW, errors="replace")
        return parse_nvidia_smi(r.stdout) if r.returncode == 0 else None
    except Exception:  # noqa: BLE001
        return None


# ------------------------------------------------------------------ CPU
class _PPI(ctypes.Structure):
    _fields_ = [("Number", ctypes.c_ulong), ("MaxMhz", ctypes.c_ulong), ("CurrentMhz", ctypes.c_ulong),
                ("MhzLimit", ctypes.c_ulong), ("MaxIdleState", ctypes.c_ulong), ("CurrentIdleState", ctypes.c_ulong)]


def read_cpu_freq() -> tuple[float | None, float | None]:
    """(текущая МГц, максимум МГц). Windows: CallNtPowerInformation, иначе psutil."""
    if sys.platform == "win32":
        try:
            import psutil
            n = psutil.cpu_count(logical=True) or 1
            buf = (_PPI * n)()
            rc = ctypes.WinDLL("powrprof.dll").CallNtPowerInformation(11, None, 0, ctypes.byref(buf), ctypes.sizeof(buf))
            if rc == 0:
                cur = sum(b.CurrentMhz for b in buf) / n
                return cur, float(max(b.MaxMhz for b in buf))
        except Exception:  # noqa: BLE001
            pass
    try:
        import psutil
        f = psutil.cpu_freq()
        if f:
            return f.current, f.max or None
    except Exception:  # noqa: BLE001
        pass
    return None, None


# ------------------------------------------------------------------ LibreHardwareMonitor + батарея (один вызов PowerShell)
PS_SCRIPT = r"""
$env:PSModulePath="$PSHOME\Modules"
$o=@{}
try{$o.lhm=@(Get-CimInstance -Namespace root/LibreHardwareMonitor -ClassName Sensor -ErrorAction Stop |
  Where-Object {$_.SensorType -in 'Temperature','Power'} | Select-Object Name,SensorType,Value,Parent,Identifier)}catch{}
try{$o.bat=@(Get-CimInstance -Namespace root/wmi -ClassName BatteryStatus -ErrorAction Stop |
  Select-Object ChargeRate,DischargeRate,PowerOnline,Charging,Discharging)}catch{}
$o|ConvertTo-Json -Depth 4 -Compress
"""


def parse_extra(text: str) -> dict:
    """Разбор JSON от PowerShell: температура/мощность CPU (LHM) и мощность батареи."""
    out = {"cpu_temp": None, "cpu_power": None, "bat_watts": None, "bat_charging": None}
    try:
        data = json.loads(text) if text.strip() else {}
    except ValueError:
        return out
    for s in data.get("lhm") or []:
        ident = str(s.get("Identifier", "")).lower()
        if "/cpu" not in ident and "/amdcpu" not in ident and "/intelcpu" not in ident:
            continue
        name = str(s.get("Name", "")).lower()
        val = _num(s.get("Value"))
        if val is None:
            continue
        if s.get("SensorType") == "Temperature" and ("package" in name or "tctl" in name or "average" in name
                                                    or (out["cpu_temp"] is None and "core" in name)):
            out["cpu_temp"] = val if out["cpu_temp"] is None or "package" in name or "tctl" in name else out["cpu_temp"]
        if s.get("SensorType") == "Power" and "package" in name:
            out["cpu_power"] = val
    bat = data.get("bat")
    if isinstance(bat, dict):
        bat = [bat]
    for b in bat or []:
        dis, chg = _num(b.get("DischargeRate")) or 0, _num(b.get("ChargeRate")) or 0
        if dis > 0:
            out["bat_watts"], out["bat_charging"] = dis / 1000.0, False
        elif chg > 0:
            out["bat_watts"], out["bat_charging"] = chg / 1000.0, True
    return out


_RAPL = None


def read_extra_linux() -> dict:
    """Температура CPU (psutil/hwmon), мощность CPU (RAPL, если читается), мощность батареи (sysfs)."""
    global _RAPL
    from . import linux
    if _RAPL is None:
        _RAPL = linux.RaplMeter()
    w, charging = linux.battery_watts()
    return {"cpu_temp": linux.cpu_temp(), "cpu_power": _RAPL.watts(), "bat_watts": w, "bat_charging": charging}


def read_extra() -> dict:
    if sys.platform.startswith("linux"):
        try:
            return read_extra_linux()
        except Exception:  # noqa: BLE001
            return parse_extra("")
    if sys.platform != "win32":
        return parse_extra("")
    try:
        r = subprocess.run([sysexe("powershell"), "-NoProfile", "-NonInteractive", "-Command", PS_SCRIPT],
                           capture_output=True, text=True, timeout=8, creationflags=NO_WINDOW, errors="replace")
        return parse_extra(r.stdout)
    except Exception:  # noqa: BLE001
        return parse_extra("")


# ------------------------------------------------------------------ сборщик
class Sensors:
    """Фоновый сборщик. Включайте start() только пока вкладка видна, stop() когда её закрыли."""
    HISTORY = 60

    def __init__(self, gpu_reader=None, extra_reader=read_extra, freq_reader=read_cpu_freq):
        self._gpu_reader, self._extra_reader, self._freq_reader = gpu_reader, extra_reader, freq_reader
        self._smi = find_nvidia_smi()
        self._gpu = None                 # общий источник для любой видеокарты (NVIDIA, Radeon, Intel)
        self.data: dict = {}
        self.hist = {k: deque(maxlen=self.HISTORY) for k in ("gpu_temp", "gpu_util", "cpu_util", "gpu_power")}
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._extra: dict = {}
        self._extra_at = 0.0
        self.interval = 1.0              # сек между замерами
        self.gpu_enabled = True          # False: не будим дискретную видеокарту запросом nvidia-smi

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self):
        if self.running:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="sensors")
        self._thread.start()

    def stop(self):
        self._stop.set()

    def sample(self) -> dict:
        import psutil
        d: dict = {"ts": time.time()}
        if not self.gpu_enabled:
            d["gpu"] = None
        elif self._gpu_reader is not None:
            d["gpu"] = self._gpu_reader(self._smi)
        else:
            if self._gpu is None:
                from .gpuinfo import GpuReader
                self._gpu = GpuReader(self._smi)
            d["gpu"] = self._gpu.read()
        d["cpu_util"] = psutil.cpu_percent(interval=None)
        d["cpu_clock"], d["cpu_clock_max"] = self._freq_reader()
        if time.time() - self._extra_at > 3:
            self._extra, self._extra_at = self._extra_reader(), time.time()
        d.update(self._extra)
        try:
            b = psutil.sensors_battery()
            d["bat_percent"], d["bat_plugged"] = (b.percent, b.power_plugged) if b else (None, None)
        except Exception:  # noqa: BLE001
            d["bat_percent"], d["bat_plugged"] = None, None
        g = d["gpu"] or {}
        for key, v in (("gpu_temp", g.get("temp")), ("gpu_util", g.get("util")),
                       ("cpu_util", d["cpu_util"]), ("gpu_power", g.get("power"))):
            self.hist[key].append(v)
        self.data = d
        return d

    def _loop(self):
        try:
            import psutil
            psutil.cpu_percent(interval=None)
        except Exception:  # noqa: BLE001
            pass
        while not self._stop.is_set():
            try:
                self.sample()
            except Exception:  # noqa: BLE001
                log.exception("sensors")
            self._stop.wait(self.interval)

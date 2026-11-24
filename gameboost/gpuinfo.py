"""Какая видеокарта стоит в компьютере и её показания — одинаково для NVIDIA, AMD Radeon и Intel.

Определение (без сторонних программ):
  * Windows — список видеоадаптеров системы (EnumDisplayDevices): имя и производитель по коду PCI;
  * Linux — /sys/class/drm/cardN/device (код производителя) и имя из драйвера или lspci.
Показания: NVIDIA — nvidia-smi; Radeon — драйвер (Windows: ADL, Linux: amdgpu); остальное — загрузка
по счётчикам Windows «GPU Engine». Чего драйвер не даёт, того просто нет (None), без подсказок.
"""
from __future__ import annotations

import glob
import logging
import os
import re
import subprocess
import sys

log = logging.getLogger("gameboost.gpuinfo")

VENDORS = {"10de": "NVIDIA", "1002": "AMD", "1022": "AMD", "8086": "Intel"}
_CACHE: list[dict] | None = None


def vendor_of(text: str) -> str:
    m = re.search(r"VEN_([0-9A-F]{4})", text or "", re.I) or re.search(r"0x([0-9a-f]{4})", text or "", re.I)
    return VENDORS.get(m.group(1).lower(), "") if m else ""


def _clean(name: str) -> str:
    name = re.sub(r"\((R|TM)\)", "", name or "", flags=re.I)
    return re.sub(r"\s+", " ", name).strip()


def _windows() -> list[dict]:
    import ctypes
    from ctypes import wintypes

    class DD(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("DeviceName", wintypes.WCHAR * 32), ("DeviceString", wintypes.WCHAR * 128),
                    ("StateFlags", wintypes.DWORD), ("DeviceID", wintypes.WCHAR * 128), ("DeviceKey", wintypes.WCHAR * 128)]
    out, seen = [], set()
    i = 0
    while True:
        dd = DD()
        dd.cb = ctypes.sizeof(DD)
        if not ctypes.windll.user32.EnumDisplayDevicesW(None, i, ctypes.byref(dd), 0):
            break
        i += 1
        name = _clean(dd.DeviceString)
        vendor = vendor_of(dd.DeviceID)
        if not name or "basic display" in name.lower() or "remote" in name.lower() or name in seen:
            continue
        seen.add(name)
        out.append({"name": name, "vendor": vendor, "primary": bool(dd.StateFlags & 0x4)})
    return out


def _lspci_names() -> dict[str, str]:
    """PCI-адрес -> имя видеокарты из lspci (если он есть)."""
    try:
        r = subprocess.run(["lspci", "-mm"], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return {}
    out = {}
    for line in r.stdout.splitlines():
        parts = re.findall(r'"([^"]*)"', line)
        slot = line.split(" ", 1)[0]
        if len(parts) >= 3 and re.search(r"VGA|3D|Display", parts[0]):
            dev = parts[2]
            m = re.search(r"\[([^\]]+)\]\s*$", dev)                      # «Ellesmere [Radeon RX 470/480/570/580]»
            out[slot] = m.group(1) if m else dev
    return out


def _linux(base: str = "/sys/class/drm") -> list[dict]:
    out, seen = [], set()
    names = None
    for dev in sorted(glob.glob(os.path.join(base, "card[0-9]*", "device"))):
        real = os.path.realpath(dev)
        if real in seen:
            continue
        seen.add(real)
        try:
            vid = open(os.path.join(dev, "vendor"), encoding="utf-8").read().strip()
        except OSError:
            continue
        vendor = vendor_of(vid)
        name = ""
        try:
            name = open(os.path.join(dev, "product_name"), encoding="utf-8").read().strip()
        except OSError:
            pass
        if not name:
            if names is None:
                names = _lspci_names()
            slot = os.path.basename(real)
            name = names.get(slot) or names.get(slot.split(":", 1)[-1], "")
        if vendor == "NVIDIA" and not name:
            try:
                info = glob.glob("/proc/driver/nvidia/gpus/*/information")
                txt = open(info[0], encoding="utf-8").read() if info else ""
                m = re.search(r"Model:\s*(.+)", txt)
                name = m.group(1).strip() if m else ""
            except OSError:
                pass
        if not name:
            name = {"AMD": "AMD Radeon", "NVIDIA": "NVIDIA GeForce", "Intel": "Intel Graphics"}.get(vendor, "")
        if name:
            out.append({"name": _clean(name), "vendor": vendor, "primary": False})
    return out


def detect(refresh: bool = False) -> list[dict]:
    """Все видеокарты: [{"name", "vendor", "primary"}], дискретные первыми."""
    global _CACHE
    if _CACHE is not None and not refresh:
        return _CACHE
    try:
        gpus = _windows() if sys.platform == "win32" else _linux() if sys.platform.startswith("linux") else []
    except Exception:  # noqa: BLE001
        log.exception("gpu detect")
        gpus = []
    order = {"NVIDIA": 0, "AMD": 1, "Intel": 2}
    gpus.sort(key=lambda g: (order.get(g["vendor"], 3), not g["primary"]))
    _CACHE = gpus
    return gpus


def main_gpu() -> dict | None:
    """Видеокарта для игр: дискретная NVIDIA/AMD, иначе встроенная."""
    g = detect()
    return g[0] if g else None


def label() -> str:
    """Короткое имя для интерфейса: «AMD Radeon RX 580 Series», «NVIDIA RTX 5000 Ada …»."""
    g = main_gpu()
    if not g:
        return ""
    name = g["name"]
    if g["vendor"] and not name.lower().startswith(g["vendor"].lower()):
        name = f"{g['vendor']} {name}"
    return name


# ---------------------------------------------------------------- показания для «Монитора»
class GpuReader:
    """Один источник показаний для выбранной карты. read() -> dict (поля могут быть None) или None."""

    def __init__(self, smi: str | None = None):
        self.smi = smi
        self.gpu = main_gpu()
        self._pdh = None
        self._pdh_tried = False

    def _total_util_windows(self) -> float | None:
        if not self._pdh_tried:
            self._pdh_tried = True
            try:
                from .gpu import PdhGpuMonitor
                self._pdh = PdhGpuMonitor()
            except Exception:  # noqa: BLE001
                self._pdh = None
        if self._pdh is None:
            return None
        try:
            vals = self._pdh.sample()
            return min(100.0, sum(vals.values())) if vals is not None else None
        except Exception:  # noqa: BLE001
            return None

    def read(self) -> dict | None:
        from . import sensors
        vendor = (self.gpu or {}).get("vendor", "")
        name = label()
        d = None
        if self.smi and vendor in ("NVIDIA", ""):
            d = sensors.read_gpu(self.smi)
        elif vendor == "AMD" and sys.platform == "win32":
            from . import amd
            a = amd.adl()
            if a is not None:
                d = a.status()
        elif vendor == "AMD" and sys.platform.startswith("linux"):
            from . import linux
            d = linux.read_amd_gpu()
        if d is None and not name:
            return None
        d = dict(d or {})
        for k in ("temp", "util", "clock", "clock_max", "power", "power_limit", "mem_used", "mem_total"):
            d.setdefault(k, None)
        if name:
            d["name"] = name
        if d["util"] is None and sys.platform == "win32":
            d["util"] = self._total_util_windows()
        return d

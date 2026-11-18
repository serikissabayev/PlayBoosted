"""Нагрузка 3D-движка GPU по процессам.

Основной источник: счётчики Windows "GPU Engine" (те же, что в диспетчере задач),
работают для NVIDIA/AMD/Intel. Запасной: nvidia-smi pmon.
"""
from __future__ import annotations

import logging
import re
import subprocess
import sys
import time

from .i18n import N_, tr

log = logging.getLogger("gameboost.gpu")

_PID_RE = re.compile(r"pid_(\d+)_", re.I)


class GpuMonitor:
    _skey = N_("нет данных")
    _skw: dict = {}
    available = False

    @property
    def status(self) -> str:
        return tr(self._skey, **self._skw)

    def sample(self) -> dict[int, float]:
        """pid -> загрузка 3D-движка, %."""
        return {}


class NullGpuMonitor(GpuMonitor):
    _skey = N_("недоступен")


class FakeGpuMonitor(GpuMonitor):
    """Для тестов."""
    available = True
    _skey = "fake"

    def __init__(self):
        self.values: dict[int, float] = {}

    def sample(self):
        return dict(self.values)


class GpuVram:
    """Windows: видеопамять каждого процесса (счётчики «GPU Process Memory», как в диспетчере задач), МБ."""

    def __init__(self):
        import win32pdh  # type: ignore
        self._pdh = win32pdh
        self._query = win32pdh.OpenQuery()
        self._counters: dict[str, object] = {}
        self._at = 0.0

    def _refresh(self):
        pdh = self._pdh
        try:
            inst = pdh.EnumObjectItems(None, None, "GPU Process Memory", pdh.PERF_DETAIL_WIZARD)[1]
        except Exception:  # noqa: BLE001
            inst = []
        for i in set(self._counters) - set(inst):
            try:
                pdh.RemoveCounter(self._counters.pop(i))
            except Exception:  # noqa: BLE001
                self._counters.pop(i, None)
        for i in inst:
            if i not in self._counters:
                try:
                    self._counters[i] = pdh.AddEnglishCounter(self._query, rf"\GPU Process Memory({i})\Dedicated Usage")
                except Exception:  # noqa: BLE001
                    pass

    def sample(self) -> dict[int, float]:
        pdh = self._pdh
        if time.monotonic() - self._at > 10:
            self._at = time.monotonic()
            self._refresh()
        try:
            pdh.CollectQueryData(self._query)
        except Exception:  # noqa: BLE001
            return {}
        out: dict[int, float] = {}
        for inst, h in self._counters.items():
            m = _PID_RE.search(inst)
            if not m:
                continue
            try:
                _, val = pdh.GetFormattedCounterValue(h, pdh.PDH_FMT_LARGE)
            except Exception:  # noqa: BLE001
                continue
            pid = int(m.group(1))
            out[pid] = out.get(pid, 0.0) + float(val) / (1024 * 1024)
        return out


def create_vram():
    """Источник видеопамяти по процессам или None."""
    if sys.platform != "win32":
        return None
    try:
        return GpuVram()
    except Exception:  # noqa: BLE001
        return None


class PdhGpuMonitor(GpuMonitor):
    def __init__(self):
        import win32pdh  # type: ignore
        self._pdh = win32pdh
        self._query = win32pdh.OpenQuery()
        self._counters: dict[str, object] = {}
        self._last_refresh = 0.0
        self._warm = 0
        self._obj: str | None = None
        self._refresh()
        if not self._counters:
            raise RuntimeError(tr("счётчики GPU Engine не найдены"))
        self.available = True
        self._skey = N_("счётчики Windows (GPU Engine), {n} шт.")
        self._skw = {"n": len(self._counters)}

    def _instances(self):
        """Экземпляры счётчика GPU Engine. На не-английской Windows имя объекта может быть
        локализовано, тогда ищем объект по формату экземпляров (pid_..._engtype_...)."""
        pdh = self._pdh
        if self._obj:
            return pdh.EnumObjectItems(None, None, self._obj, pdh.PERF_DETAIL_WIZARD)[1]
        try:
            inst = pdh.EnumObjectItems(None, None, "GPU Engine", pdh.PERF_DETAIL_WIZARD)[1]
            self._obj = "GPU Engine"
            return inst
        except Exception:  # noqa: BLE001
            pass
        for obj in pdh.EnumObjects(None, None, pdh.PERF_DETAIL_WIZARD, True):
            try:
                inst = pdh.EnumObjectItems(None, None, obj, pdh.PERF_DETAIL_WIZARD)[1]
            except Exception:  # noqa: BLE001
                continue
            if any(i.lower().startswith("pid_") and "engtype_" in i.lower() for i in inst):
                self._obj = obj
                return inst
        raise RuntimeError(tr("объект GPU Engine не найден"))

    def _refresh(self):
        pdh = self._pdh
        instances = self._instances()
        wanted = {i for i in instances if i.lower().endswith("engtype_3d")}
        for inst in set(self._counters) - wanted:
            try:
                pdh.RemoveCounter(self._counters.pop(inst))
            except Exception:  # noqa: BLE001
                self._counters.pop(inst, None)
        for inst in wanted - set(self._counters):
            path = rf"\GPU Engine({inst})\Utilization Percentage"
            try:
                self._counters[inst] = pdh.AddEnglishCounter(self._query, path)
            except Exception:  # noqa: BLE001
                continue
        self._last_refresh = time.monotonic()

    def sample(self):
        pdh = self._pdh
        if time.monotonic() - self._last_refresh > 6:
            try:
                self._refresh()
            except Exception as e:  # noqa: BLE001
                log.debug("refresh gpu counters: %s", e)
        try:
            pdh.CollectQueryData(self._query)
        except Exception:  # noqa: BLE001
            return {}
        self._warm += 1
        if self._warm < 2:  # для первой выборки нет дельты
            return {}
        out: dict[int, float] = {}
        for inst, h in self._counters.items():
            m = _PID_RE.search(inst)
            if not m:
                continue
            try:
                _, val = pdh.GetFormattedCounterValue(h, pdh.PDH_FMT_DOUBLE)
            except Exception:  # noqa: BLE001
                continue
            pid = int(m.group(1))
            out[pid] = min(100.0, out.get(pid, 0.0) + float(val))
        return out


class NvidiaSmiGpuMonitor(GpuMonitor):
    """Запасной вариант для NVIDIA: nvidia-smi pmon (колонка sm)."""

    def __init__(self):
        r = self._run()
        if r is None:
            raise RuntimeError(tr("nvidia-smi pmon недоступен"))
        self.available = True
        self._skey = "nvidia-smi pmon"

    @staticmethod
    def _run():
        try:
            flags = 0x08000000 if sys.platform == "win32" else 0
            r = subprocess.run(["nvidia-smi", "pmon", "-c", "1", "-s", "u"], capture_output=True,
                               text=True, timeout=8, creationflags=flags)
            return r.stdout if r.returncode == 0 else None
        except Exception:  # noqa: BLE001
            return None

    def sample(self):
        out = self._run()
        res: dict[int, float] = {}
        if not out:
            return res
        for line in out.splitlines():
            if line.startswith("#") or not line.strip():
                continue
            parts = line.split()
            # gpu pid type sm mem enc dec ...
            if len(parts) >= 4 and parts[1].isdigit():
                try:
                    res[int(parts[1])] = float(parts[3]) if parts[3] != "-" else 0.0
                except ValueError:
                    pass
        return res


class DrmGpuMonitor(GpuMonitor):
    """Linux, AMD/Intel: нагрузка 3D-движка по процессам из /proc/PID/fdinfo (ядро 5.19+)."""

    def __init__(self):
        from . import linux
        self._s = linux.DrmFdinfoSampler()
        if not linux._amd_cards("/sys/class/drm") and not self._has_intel():
            raise RuntimeError(tr("драйвер DRM без fdinfo"))
        self.available = True
        self._skey = "DRM fdinfo"

    @staticmethod
    def _has_intel() -> bool:
        from . import linux
        import glob
        return any((linux.read_text(d + "/vendor") or "") == "0x8086" for d in glob.glob("/sys/class/drm/card[0-9]*/device"))

    def sample(self):
        return self._s.sample()


def create_monitor() -> GpuMonitor:
    if sys.platform.startswith("linux"):
        order = (NvidiaSmiGpuMonitor, DrmGpuMonitor)
    elif sys.platform == "win32":
        order = (PdhGpuMonitor, NvidiaSmiGpuMonitor)
    else:
        return NullGpuMonitor()
    errors = []
    for cls in order:
        try:
            return cls()
        except Exception as e:  # noqa: BLE001
            errors.append(f"{cls.__name__}: {e}")
            log.warning("GPU monitor %s: %s", cls.__name__, e)
    m = NullGpuMonitor()
    m._skey = N_("недоступен ({errors}). Работает только список игр")
    m._skw = {"errors": "; ".join(errors)}
    return m

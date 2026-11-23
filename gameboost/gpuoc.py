"""Разгон видеокарты по уровням: Low 3%, Medium 5%, High 7%, Critical 10% от максимальной частоты ядра.

NVIDIA: через NVML (nvml.dll входит в драйвер), смещение частоты ядра GPC. Нужны права администратора.
AMD: Polaris/Vega на Windows через ADL OverdriveN, любая Radeon на Linux через amdgpu (модуль amd.py).
Любое смещение сбрасывается при выходе из программы, при выходе из режима «Игра» и при запуске программы.
"""
from __future__ import annotations

import atexit
import logging
import os
import sys

log = logging.getLogger("gameboost.oc")

LEVEL_PERCENT = {0: 0, 1: 3, 2: 5, 3: 7, 4: 10}
LEVEL_NAMES = {0: "Off", 1: "Low", 2: "Medium", 3: "High", 4: "Critical"}
TEMP_LIMIT_C = 87               # выше этой температуры разгон снимается сам
STEP_MHZ = 15                  # шаг смещения у видеокарт NVIDIA

# коды результата
OK, NO_ADMIN, UNSUPPORTED, FAILED, LOCKED = "ok", "admin", "unsupported", "failed", "locked"


def percent_to_offset(max_clock_mhz: int, percent: float, limit: int | None = None) -> int:
    """Процент от максимальной частоты -> смещение в МГц, кратное шагу 15 (не больше limit, если он известен)."""
    if percent <= 0 or max_clock_mhz <= 0:
        return 0
    off = int(round(max_clock_mhz * percent / 100 / STEP_MHZ)) * STEP_MHZ
    off = max(off, STEP_MHZ)
    if limit is not None:
        off = min(off, (limit // STEP_MHZ) * STEP_MHZ)
    return off


class NullOC:
    """Нет поддерживаемой карты (или не Windows)."""
    vendor = ""
    name = ""
    available = False

    def __init__(self, reason: str = UNSUPPORTED, vendor: str = "", name: str = "", hint: str = "", diag: str = ""):
        self.reason = reason
        self.vendor = vendor
        self.name = name
        self.hint = hint            # amd_od: на Linux разгон Radeon выключен в системе, включается одним нажатием
        self._diag = diag
        self.offset = 0

    def diagnostics(self) -> str:
        return self._diag or (f"{self.vendor} {self.name}: разгон недоступен ({self.reason})" if self.vendor
                              else "нет поддерживаемой видеокарты")

    def apply(self, percent: float) -> tuple[str, int]:
        return self.reason, 0

    def reset(self) -> bool:
        return True

    def current_offset(self) -> int | None:
        return None

    def power_ratio(self) -> float | None:
        return None

    def process_vram_mb(self) -> dict[int, float]:
        return {}

    def set_clock_cap(self, pct: int) -> bool:
        return False


def _clock_offset_struct():
    import ctypes

    class ClockOffset(ctypes.Structure):          # nvmlClockOffset_v1_t
        _fields_ = [("version", ctypes.c_uint), ("type", ctypes.c_uint), ("pstate", ctypes.c_uint),
                    ("clockOffsetMHz", ctypes.c_int), ("minClockOffsetMHz", ctypes.c_int),
                    ("maxClockOffsetMHz", ctypes.c_int)]
    return ClockOffset


def _new_offset(type_: int = 0):
    """NVML_STRUCT_VERSION(ClockOffset, 1) = sizeof | (1 << 24); тип 0 = GRAPHICS, P-state 0."""
    import ctypes
    S = _clock_offset_struct()
    s = S()
    s.version = ctypes.sizeof(S) | (1 << 24)
    s.type, s.pstate = type_, 0
    return s


class NvmlOC:
    available = True
    vendor = "NVIDIA"

    def __init__(self, lib):
        self.lib = lib
        self.offset = 0
        self._dirty = False                # мы ставили ненулевое смещение и ещё не подтвердили сброс
        self.handle = None
        self.name = ""
        self.max_clock = 0
        self._init()

    @staticmethod
    def _c():
        import ctypes
        return ctypes

    def _init(self):
        ct = self._c()
        L = self.lib
        if L.nvmlInit_v2() != 0:
            raise OSError("nvmlInit failed")
        h = ct.c_void_p()
        if L.nvmlDeviceGetHandleByIndex_v2(0, ct.byref(h)) != 0:
            raise OSError("no NVIDIA device")
        self.handle = h
        buf = ct.create_string_buffer(96)
        if L.nvmlDeviceGetName(h, buf, 96) == 0:
            self.name = buf.value.decode(errors="replace")
        mx = ct.c_uint()
        if L.nvmlDeviceGetMaxClockInfo(h, 0, ct.byref(mx)) == 0:      # 0 = NVML_CLOCK_GRAPHICS
            self.max_clock = mx.value

    def offset_range(self) -> tuple[int, int] | None:
        """Допустимый диапазон смещения ядра (мин, макс) в МГц по данным драйвера. (0, 0) = карта не даёт разгонять."""
        ct = self._c()
        fn = getattr(self.lib, "nvmlDeviceGetClockOffsets", None)      # новый API (драйверы 555+)
        if fn is not None:
            s = _new_offset()
            if fn(self.handle, ct.byref(s)) == 0:
                return s.minClockOffsetMHz, s.maxClockOffsetMHz
        lo, hi = ct.c_int(), ct.c_int()
        fn = getattr(self.lib, "nvmlDeviceGetGpcClkMinMaxVfOffset", None)
        if fn and fn(self.handle, ct.byref(lo), ct.byref(hi)) == 0:
            return lo.value, hi.value
        return None

    def current_offset(self) -> int | None:
        """Смещение, которое сейчас стоит в драйвере (None = драйвер не сообщает)."""
        ct = self._c()
        fn = getattr(self.lib, "nvmlDeviceGetClockOffsets", None)
        if fn is not None:
            s = _new_offset()
            if fn(self.handle, ct.byref(s)) == 0:
                return int(s.clockOffsetMHz)
        old = getattr(self.lib, "nvmlDeviceGetGpcClkVfOffset", None)   # старый API
        if old is not None:
            v = ct.c_int()
            if old(self.handle, ct.byref(v)) == 0:
                return int(v.value)
        return None

    def _zero(self) -> bool:
        """Снять разгон наверняка: ноль через ОБА вызова драйвера (каким бы ни ставили), затем проверка чтением."""
        ct = self._c()
        rcs = []
        fn = getattr(self.lib, "nvmlDeviceSetClockOffsets", None)
        if fn is not None:
            s = _new_offset()
            s.clockOffsetMHz = 0
            rcs.append(fn(self.handle, ct.byref(s)))
        old = getattr(self.lib, "nvmlDeviceSetGpcClkVfOffset", None)
        if old is not None:
            rcs.append(old(self.handle, ct.c_int(0)))
        cur = self.current_offset()
        if any(rc == 0 for rc in rcs):
            return cur in (0, None)
        log.info("oc zero: driver refused %s, current offset %s", rcs, cur)
        return (not self._dirty) and cur in (0, None)     # отказ не страшен, только если мы сами ничего не ставили

    def _set(self, off: int) -> int:
        """Ставит смещение: сначала новый nvmlDeviceSetClockOffsets, затем старый (устаревший) вызов."""
        ct = self._c()
        rc = 13                                                          # NVML_ERROR_FUNCTION_NOT_FOUND
        fn = getattr(self.lib, "nvmlDeviceSetClockOffsets", None)
        if fn is not None:
            s = _new_offset()
            s.clockOffsetMHz = off
            rc = fn(self.handle, ct.byref(s))
            if rc == 0:
                return 0
            log.info("nvmlDeviceSetClockOffsets(%s) -> %s", off, rc)
        old = getattr(self.lib, "nvmlDeviceSetGpcClkVfOffset", None)
        if old is not None:
            rc2 = old(self.handle, ct.c_int(off))
            if rc2 == 0:
                return 0
            log.info("nvmlDeviceSetGpcClkVfOffset(%s) -> %s", off, rc2)
            rc = rc2 if rc in (13, 3) else rc
        return rc

    def apply(self, percent: float) -> tuple[str, int]:
        rng = self.offset_range()
        if rng is not None and rng[1] <= 0:
            return LOCKED, 0                       # драйвер/BIOS ноутбука не разрешают положительное смещение
        off = percent_to_offset(self.max_clock, percent, rng[1] if rng else None)
        rc = self._set(off)
        if rc == 0:
            self.offset = off
            self._dirty = self._dirty or off != 0
            return OK, off
        return {4: NO_ADMIN, 3: UNSUPPORTED, 13: UNSUPPORTED}.get(rc, FAILED), 0

    def reset(self) -> bool:
        """True только если сброс подтверждён. False = разгон мог остаться, вызывающий обязан повторить."""
        try:
            ok = self._zero() if self.handle is not None else True
        except Exception:  # noqa: BLE001
            log.exception("oc reset")
            return False
        if ok:
            self.offset, self._dirty = 0, False
        return ok

    def temperature(self) -> int | None:
        """Температура ядра GPU, °C (для предохранителя разгона)."""
        ct = self._c()
        t = ct.c_uint()
        fn = getattr(self.lib, "nvmlDeviceGetTemperature", None)
        if fn is not None and self.handle is not None and fn(self.handle, 0, ct.byref(t)) == 0:
            return int(t.value)
        return None

    # ---------------------------------------------------------------- умный режим
    def power_ratio(self) -> float | None:
        """Сколько видеокарта тратит сейчас от своего лимита мощности (0..1+). Для распознавания лёгких игр."""
        ct = self._c()
        use, lim = ct.c_uint(), ct.c_uint()
        fu = getattr(self.lib, "nvmlDeviceGetPowerUsage", None)
        fl = getattr(self.lib, "nvmlDeviceGetEnforcedPowerLimit", None)
        if fu is None or fl is None or self.handle is None:
            return None
        if fu(self.handle, ct.byref(use)) != 0 or fl(self.handle, ct.byref(lim)) != 0 or lim.value == 0:
            return None
        return use.value / lim.value

    def process_vram_mb(self) -> dict[int, float]:
        """Видеопамять процессов (МБ). На Linux драйвер её сообщает; на Windows обычно нет, там берём счётчики PDH."""
        ct = self._c()
        fn = getattr(self.lib, "nvmlDeviceGetGraphicsRunningProcesses_v3", None) or \
            getattr(self.lib, "nvmlDeviceGetGraphicsRunningProcesses_v2", None)
        if fn is None or self.handle is None:
            return {}

        class Info(ct.Structure):
            _fields_ = [("pid", ct.c_uint), ("usedGpuMemory", ct.c_ulonglong),
                        ("gpuInstanceId", ct.c_uint), ("computeInstanceId", ct.c_uint)]
        n = ct.c_uint(64)
        arr = (Info * 64)()
        if fn(self.handle, ct.byref(n), arr) != 0:
            return {}
        out: dict[int, float] = {}
        for i in range(min(n.value, 64)):
            mem = arr[i].usedGpuMemory
            if mem and mem < (1 << 62):                    # «недоступно» драйвер отдаёт огромным числом
                out[int(arr[i].pid)] = mem / (1024 * 1024)
        return out

    def set_clock_cap(self, pct: int) -> bool:
        """Ограничить частоту ядра pct% от максимальной (лёгкие игры: тише и холоднее). 0 или 100 = снять."""
        ct = self._c()
        if self.handle is None:
            return False
        if pct <= 0 or pct >= 100:
            fn = getattr(self.lib, "nvmlDeviceResetGpuLockedClocks", None)
            return fn is not None and fn(self.handle) == 0
        fn = getattr(self.lib, "nvmlDeviceSetGpuLockedClocks", None)
        if fn is None or not self.max_clock:
            return False
        top = max(300, int(self.max_clock * pct / 100))
        return fn(self.handle, ct.c_uint(min(210, top)), ct.c_uint(top)) == 0

    def diagnostics(self) -> str:
        rng = self.offset_range()
        return (f"{self.name}: max {self.max_clock} MHz, offset range "
                f"{'unknown' if rng is None else f'{rng[0]}..{rng[1]} MHz'}, "
                f"new API {'yes' if getattr(self.lib, 'nvmlDeviceSetClockOffsets', None) else 'no'}")


class HelperOC:
    """Linux без root: читаем карту сами, а менять частоту просим помощника с правами root (см. roothelper)."""
    available = True

    def __init__(self, inner):
        self.inner = inner
        self.offset = 0
        self._dirty = False

    def __getattr__(self, name):
        return getattr(self.inner, name)

    def set_clock_cap(self, pct: int) -> bool:
        return _helper_clock_cap(pct)

    def apply(self, percent: float) -> tuple[str, int]:
        from . import roothelper
        rng = self.inner.offset_range()
        if rng is not None and rng[1] <= 0:
            return LOCKED, 0
        code, off = roothelper.oc(int(percent))
        self._dirty = True                 # даже при ошибке: помощник мог успеть поставить частоту
        if code == OK:
            self.offset = off
        return code, off

    def reset(self) -> bool:
        """Сброс через помощника. Показаниям драйвера «смещение 0» не верим: вызывают нас, только когда есть что снимать."""
        try:
            from . import roothelper
            ok = roothelper.oc(0)[0] == OK
        except Exception:  # noqa: BLE001
            log.exception("oc reset (helper)")
            return False
        if ok:
            self.offset, self._dirty = 0, False
        return ok


class AmdOC:
    """Radeon: та же оболочка, что у NVIDIA, вокруг amd.AmdSysfs (Linux, от root) или amd.AdlOdn (Windows)."""
    available = True
    vendor = "AMD"

    def __init__(self, dev):
        self.dev = dev
        self.name = dev.name
        self.offset = 0
        self._dirty = False

    def __getattr__(self, name):
        return getattr(self.dev, name)

    def apply(self, percent: float) -> tuple[str, int]:
        self._dirty = True
        code, off = self.dev.apply(percent)
        if code == OK:
            self.offset = off
        return code, off

    def reset(self) -> bool:
        ok = self.dev.reset()
        if ok:
            self.offset, self._dirty = 0, False
        return ok


def _helper_clock_cap(pct: int) -> bool:
    from . import roothelper
    return roothelper.clock_cap(pct)


def _load_nvml():
    import ctypes
    last = None
    if sys.platform.startswith("linux"):
        paths = ("libnvidia-ml.so.1", "libnvidia-ml.so")
    else:
        paths = ("nvml.dll", r"C:\Program Files\NVIDIA Corporation\NVSMI\nvml.dll")
    for path in paths:
        try:
            return ctypes.CDLL(path)
        except OSError as e:
            last = e
    raise last or OSError("NVML library not found")


def _amd_name() -> str:
    if sys.platform.startswith("linux"):
        from . import linux
        return linux.amd_gpu_name()
    try:
        import subprocess
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command", "(Get-CimInstance Win32_VideoController).Name"],
            capture_output=True, text=True, timeout=8, creationflags=0x08000000).stdout
        for line in out.splitlines():
            if "radeon" in line.lower() or line.strip().upper().startswith("AMD"):
                return line.strip()
    except Exception:  # noqa: BLE001
        pass
    return ""


def create_oc():
    """Выбрать бэкенд разгона для этого компьютера."""
    if sys.platform not in ("win32",) and not sys.platform.startswith("linux"):
        return NullOC(UNSUPPORTED)
    try:
        oc = NvmlOC(_load_nvml())
        if sys.platform.startswith("linux"):
            from . import roothelper
            if roothelper.available():
                oc = HelperOC(oc)
        atexit.register(lambda: oc.reset() if getattr(oc, "_dirty", False) else None)   # аварийный выход с нашим разгоном
        return oc
    except Exception as e:  # noqa: BLE001
        log.info("NVML недоступен: %s", e)
    amd_oc = _create_amd()
    if amd_oc is not None:
        return amd_oc
    amd = _amd_name()
    if amd:
        return NullOC(UNSUPPORTED, "AMD", amd)
    return NullOC(UNSUPPORTED)


def _create_amd():
    """Radeon: Linux — amdgpu (через помощника, если мы не root), Windows — ADL OverdriveN."""
    from . import amd
    if sys.platform.startswith("linux"):
        card = amd.linux_card()
        if card is None:
            return None
        if not card.od_enabled():
            hint = "amd_od_reboot" if os.path.exists(amd.AMD_CONF) else "amd_od"
            return NullOC(LOCKED, "AMD", card.name, hint, card.diagnostics())
        if hasattr(os, "geteuid") and os.geteuid() != 0:
            from . import roothelper
            if roothelper.available():
                oc = HelperOC(card)
                atexit.register(lambda: oc.reset() if oc._dirty else None)
                return oc
            return NullOC(NO_ADMIN, "AMD", card.name, "", card.diagnostics())
        oc = AmdOC(card)
        atexit.register(lambda: oc.reset() if oc._dirty else None)
        return oc
    if sys.platform == "win32":
        a = amd.adl()
        if a is None:
            return None
        if not a.odn:
            return NullOC(UNSUPPORTED, "AMD", a.name, "", a.diagnostics())
        oc = AmdOC(a)
        atexit.register(lambda: oc.reset() if oc._dirty else None)
        return oc
    return None


def root_device():
    """Для помощника (root): NVIDIA через NVML, иначе Radeon через amdgpu."""
    try:
        return NvmlOC(_load_nvml())
    except Exception:  # noqa: BLE001
        pass
    from . import amd
    card = amd.linux_card()
    if card is not None and card.od_enabled():
        return AmdOC(card)
    if card is not None:
        return card                                  # лимит мощности работает и без overdrive
    raise RuntimeError("нет поддерживаемой видеокарты")

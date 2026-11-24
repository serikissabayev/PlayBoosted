"""Видеокарты AMD Radeon: разгон, ограничение мощности для лёгких игр, кулер, температура.

Linux (драйвер amdgpu, файлы в /sys/class/drm/cardN/device):
  * разгон — pp_od_clk_voltage: у Polaris/Vega (RX 400/500, Vega) таблица ступеней «s N МГц мВ»,
    у RDNA «s 1 МГц»; перед записью уровень power_dpm_force_performance_level = manual, сброс «r» + «c»;
    нужен параметр ядра amdgpu.ppfeaturemask с битом overdrive (0x4000), программа включает его одним нажатием;
  * лёгкие игры — лимит мощности hwmon power1_cap;
  * кулер — hwmon pwm1 (через общий модуль fan.py).
Windows (драйвер Adrenalin, atiadlxx.dll):
  * Polaris/Vega — интерфейс OverdriveN (тот же, что у Wattman): частоты ступеней, лимит мощности, кулер.
  * RDNA (Overdrive8) пока не поддерживается: карта определяется, разгон честно недоступен.
Писать можно только с правами администратора. Каждое изменение проверяется чтением.
"""
from __future__ import annotations

import glob
import json
import logging
import os
import re
import sys
from pathlib import Path

log = logging.getLogger("gameboost.amd")

OK, NO_ADMIN, UNSUPPORTED, FAILED, LOCKED = "ok", "admin", "unsupported", "failed", "locked"
OVERDRIVE_BIT = 0x4000
AMD_CONF = "/etc/modprobe.d/playboosted-amdgpu.conf"
STATE_FILE = "/run/playboosted-amd.json"      # исходный лимит мощности (пишет помощник от root)

# Типичная мощность карт (Вт) для оценки «лёгкая или тяжёлая игра» на Windows, где драйвер даёт лимит лишь в %
BOARD_POWER_W = {"rx 590": 225, "rx 580": 185, "rx 570": 150, "rx 480": 150, "rx 470": 120, "rx 560": 80,
                 "rx 460": 75, "vega 56": 210, "vega 64": 295, "radeon vii": 300}


def board_power(name: str) -> int | None:
    low = (name or "").lower()
    for k, w in BOARD_POWER_W.items():
        if k in low:
            return w
    return None


def _read(path: str) -> str | None:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return None


def _num(path: str) -> int | None:
    t = _read(path)
    try:
        return int(t.strip()) if t is not None else None
    except ValueError:
        return None


def _write(path: str, text: str) -> bool:
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return True
    except OSError as e:
        log.info("amd write %s <- %r: %s", path, text, e)
        return False


# =============================================================================== Linux
def parse_od(text: str | None) -> dict | None:
    """Таблица pp_od_clk_voltage -> {"sclk": [(N, МГц, мВ|None)], "range": (min, max) | None}. None — overdrive выключен."""
    if not text or "OD_SCLK" not in text:
        return None
    sclk: list[tuple[int, int, int | None]] = []
    rng = None
    section = ""
    for line in text.splitlines():
        s = line.strip()
        if s.endswith(":") and s[:-1].isupper():
            section = s[:-1]
            continue
        if section == "OD_SCLK":
            m = re.match(r"(\d+):\s*(\d+)\s*mhz(?:\s+(\d+)\s*mv)?", s, re.I)
            if m:
                sclk.append((int(m.group(1)), int(m.group(2)), int(m.group(3)) if m.group(3) else None))
        elif section == "OD_RANGE":
            m = re.match(r"SCLK:\s*(\d+)\s*mhz\s+(\d+)\s*mhz", s, re.I)
            if m:
                rng = (int(m.group(1)), int(m.group(2)))
    return {"sclk": sclk, "range": rng} if sclk else None


def amd_devices(base: str = "/sys/class/drm") -> list[str]:
    out = []
    for d in sorted(glob.glob(os.path.join(base, "card[0-9]*", "device"))):
        if (_read(os.path.join(d, "vendor")) or "").strip().lower() == "0x1002" and d not in out:
            out.append(d)
    return out


class AmdSysfs:
    """Одна карта Radeon на Linux. Чтение — без прав; запись (apply/reset/set_power_cap) — только от root."""
    vendor = "AMD"

    def __init__(self, dev: str, state_file: str = STATE_FILE):
        self.dev = dev
        hw = sorted(glob.glob(os.path.join(dev, "hwmon", "hwmon*")))
        self.hw = hw[0] if hw else ""
        self.state_file = state_file
        self.name = (_read(os.path.join(dev, "product_name")) or "").strip() or "AMD Radeon"
        self.offset = 0

    # ------------------------------------------------ чтение
    def od(self) -> dict | None:
        return parse_od(_read(os.path.join(self.dev, "pp_od_clk_voltage")))

    def od_enabled(self) -> bool:
        return self.od() is not None

    def temperature(self) -> int | None:
        v = _num(os.path.join(self.hw, "temp1_input")) if self.hw else None
        return round(v / 1000) if v is not None else None

    def power_w(self) -> float | None:
        if not self.hw:
            return None
        v = _num(os.path.join(self.hw, "power1_average"))
        if v is None:
            v = _num(os.path.join(self.hw, "power1_input"))
        return v / 1e6 if v is not None else None

    def power_cap_w(self) -> float | None:
        v = _num(os.path.join(self.hw, "power1_cap")) if self.hw else None
        return v / 1e6 if v else None

    def power_ratio(self) -> float | None:
        p = self.power_w()
        cap = self._default_cap_uw()
        return p / (cap / 1e6) if p is not None and cap else None

    def current_offset(self) -> int | None:
        return None                                    # исходную частоту знает только помощник

    def offset_range(self):
        return None

    def process_vram_mb(self) -> dict[int, float]:
        return {}

    # ------------------------------------------------ запись (root)
    def _level(self, value: str) -> bool:
        return _write(os.path.join(self.dev, "power_dpm_force_performance_level"), value)

    def _od_write(self, cmd: str) -> bool:
        return _write(os.path.join(self.dev, "pp_od_clk_voltage"), cmd + "\n")

    def apply(self, percent: float) -> tuple[str, int]:
        """Верхнюю частоту ядра поднять на percent% от заводской. 0 — вернуть заводские."""
        od = self.od()
        if od is None:
            return LOCKED, 0
        if not self._level("manual"):
            return (NO_ADMIN if os.geteuid() != 0 else FAILED), 0
        if not (self._od_write("r") and self._od_write("c")):   # с заводских значений: сдвиг всегда от них
            return FAILED, 0
        base = self.od()
        if base is None:
            return FAILED, 0
        if percent <= 0:
            self._level("auto")
            self.offset = 0
            return OK, 0
        idx, top, mv = base["sclk"][-1]
        new = int(round(top * (1 + percent / 100)))
        if base["range"]:
            new = min(new, base["range"][1])
        if new <= top:
            return LOCKED, 0
        cmd = f"s {idx} {new} {mv}" if mv is not None else f"s {idx} {new}"
        if not (self._od_write(cmd) and self._od_write("c")):
            self._od_write("r")
            self._od_write("c")
            self._level("auto")
            return FAILED, 0
        after = self.od()
        got = after["sclk"][-1][1] if after else None
        if got is None or abs(got - new) > 2:
            self._od_write("r")
            self._od_write("c")
            self._level("auto")
            return FAILED, 0
        self.offset = new - top
        return OK, self.offset

    def reset(self) -> bool:
        if self.od() is None:
            return True
        ok = self._od_write("r") and self._od_write("c")
        self._level("auto")
        if ok:
            self.offset = 0
        return ok

    def _saved(self) -> dict:
        try:
            return json.loads(Path(self.state_file).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _default_cap_uw(self) -> int | None:
        if not self.hw:
            return None
        d = _num(os.path.join(self.hw, "power1_cap_default"))
        if d:
            return d
        saved = self._saved().get(os.path.realpath(self.hw))
        return int(saved) if saved else _num(os.path.join(self.hw, "power1_cap"))

    def set_clock_cap(self, pct: int) -> bool:
        """Лёгкие игры: лимит мощности pct% от заводского (0 или 100 — вернуть заводской)."""
        if not self.hw or _num(os.path.join(self.hw, "power1_cap")) is None:
            return False
        key = os.path.realpath(self.hw)
        saved = self._saved()
        if key not in saved and not os.path.exists(os.path.join(self.hw, "power1_cap_default")):
            saved[key] = _num(os.path.join(self.hw, "power1_cap"))
            try:
                Path(self.state_file).write_text(json.dumps(saved), encoding="utf-8")
            except OSError:
                pass
        default = self._default_cap_uw()
        if not default:
            return False
        if pct <= 0 or pct >= 100:
            target = default
        else:
            lo = _num(os.path.join(self.hw, "power1_cap_min")) or 0
            target = max(lo, int(default * pct / 100))
        if not _write(os.path.join(self.hw, "power1_cap"), str(target)):
            return False
        return abs((_num(os.path.join(self.hw, "power1_cap")) or 0) - target) <= 1_000_000

    def diagnostics(self) -> str:
        od = self.od()
        mask = (_read("/sys/module/amdgpu/parameters/ppfeaturemask") or "?").strip()
        lvl = (_read(os.path.join(self.dev, "power_dpm_force_performance_level")) or "?").strip()
        cap = self.power_cap_w()
        return (f"{self.name}: overdrive {'включён' if od else 'выключен'} (ppfeaturemask {mask}), уровень {lvl}, "
                f"ступени {[(i, c) for i, c, _ in od['sclk']] if od else '-'}, предел {od['range'] if od else '-'}, "
                f"лимит мощности {round(cap) if cap else '-'} Вт, температура {self.temperature()}°C")


def overdrive_mask(current: str | None) -> str | None:
    """ppfeaturemask с включённым битом overdrive или None, если он уже включён/неизвестен."""
    try:
        val = int((current or "").strip(), 0)
    except ValueError:
        return None
    if val & OVERDRIVE_BIT:
        return None
    return hex(val | OVERDRIVE_BIT)


def enable_overdrive(conf: str = AMD_CONF, mask_path: str = "/sys/module/amdgpu/parameters/ppfeaturemask",
                     run=None) -> str:
    """От root: включить разгон Radeon на Linux (параметр модуля amdgpu). Всегда нужна перезагрузка.
    "reboot" — записано, "ok" — уже включено, "failed"."""
    import subprocess
    new = overdrive_mask(_read(mask_path))
    if new is None:
        return OK if (_read(mask_path) or "").strip() else FAILED
    try:
        Path(conf).parent.mkdir(parents=True, exist_ok=True)
        Path(conf).write_text(f"options amdgpu ppfeaturemask={new}\n", encoding="utf-8")
    except OSError as e:
        log.warning("amd conf: %s", e)
        return FAILED
    run = run or (lambda cmd: subprocess.run(cmd, capture_output=True, timeout=170).returncode)
    try:
        run(["update-initramfs", "-u"])                # amdgpu грузится рано: параметр должен попасть в initramfs
    except Exception:  # noqa: BLE001
        pass
    return "reboot"


# =============================================================================== Windows: ADL OverdriveN
ADL_OK = 0
ADL_ERR_NOT_SUPPORTED = -8
ADL_ERR_NO_ADMINISTRATOR = -21
ODN_CURRENT, ODN_DEFAULT, ODN_AUTO, ODN_MANUAL = 0, 1, 2, 3


def _adl_types():
    import ctypes as ct

    class AdapterInfo(ct.Structure):
        _fields_ = [("iSize", ct.c_int), ("iAdapterIndex", ct.c_int), ("strUDID", ct.c_char * 256),
                    ("iBusNumber", ct.c_int), ("iDeviceNumber", ct.c_int), ("iFunctionNumber", ct.c_int),
                    ("iVendorID", ct.c_int), ("strAdapterName", ct.c_char * 256), ("strDisplayName", ct.c_char * 256),
                    ("iPresent", ct.c_int), ("iExist", ct.c_int), ("strDriverPath", ct.c_char * 256),
                    ("strDriverPathExt", ct.c_char * 256), ("strPNPString", ct.c_char * 256),
                    ("iOSDisplayIndex", ct.c_int)]

    class Range(ct.Structure):
        _fields_ = [("iMode", ct.c_int), ("iMin", ct.c_int), ("iMax", ct.c_int), ("iStep", ct.c_int),
                    ("iDefault", ct.c_int)]

    class Caps(ct.Structure):
        _fields_ = [("iMaximumNumberOfPerformanceLevels", ct.c_int), ("sEngineClockRange", Range),
                    ("sMemoryClockRange", Range), ("svddcRange", Range), ("power", Range),
                    ("powerTuneTemperature", Range), ("fanTemperature", Range), ("fanSpeed", Range),
                    ("minimumPerformanceClock", Range), ("_pad", ct.c_int * 64)]

    class Level(ct.Structure):
        _fields_ = [("iClock", ct.c_int), ("iVddc", ct.c_int), ("iEnabled", ct.c_int)]

    class Power(ct.Structure):
        _fields_ = [("iMode", ct.c_int), ("iTDPLimit", ct.c_int), ("iMaxOperatingTemperature", ct.c_int)]

    class Fan(ct.Structure):
        _fields_ = [("iMode", ct.c_int), ("iFanControlMode", ct.c_int), ("iCurrentFanSpeedMode", ct.c_int),
                    ("iCurrentFanSpeed", ct.c_int), ("iTargetFanSpeed", ct.c_int), ("iTargetTemperature", ct.c_int),
                    ("iMinPerformanceClock", ct.c_int), ("iMinFanLimit", ct.c_int)]

    def levels_type(n: int):
        class Levels(ct.Structure):
            _fields_ = [("iSize", ct.c_int), ("iMode", ct.c_int), ("iNumberOfPerformanceLevels", ct.c_int),
                        ("aLevels", Level * max(1, n))]
        return Levels

    return ct, AdapterInfo, Caps, Level, Power, Fan, levels_type


class AdlOdn:
    """Сессия ADL и одна карта с OverdriveN (Polaris, Vega). Создаётся только если всё это реально есть."""
    vendor = "AMD"

    def __init__(self, dll=None):
        ct, AdapterInfo, Caps, Level, Power, Fan, levels_type = _adl_types()
        self.ct, self.Caps, self.Power, self.Fan, self.levels_type = ct, Caps, Power, Fan, levels_type
        if dll is None:
            try:
                dll = ct.WinDLL("atiadlxx.dll")
            except OSError:
                dll = ct.WinDLL("atiadlxy.dll")
        self.dll = dll
        malloc = ct.CDLL("msvcrt").malloc if sys.platform == "win32" else None
        if malloc is not None:
            malloc.restype = ct.c_void_p
            malloc.argtypes = [ct.c_size_t]
        proto = ct.WINFUNCTYPE(ct.c_void_p, ct.c_int) if sys.platform == "win32" else ct.CFUNCTYPE(ct.c_void_p, ct.c_int)
        self._malloc = proto(lambda size: malloc(size) if malloc is not None else None)
        self.ctx = ct.c_void_p()
        if dll.ADL2_Main_Control_Create(self._malloc, 1, ct.byref(self.ctx)) != ADL_OK:
            raise RuntimeError("ADL не запустился")
        n = ct.c_int(0)
        dll.ADL2_Adapter_NumberOfAdapters_Get(self.ctx, ct.byref(n))
        if n.value <= 0:
            raise RuntimeError("ADL: нет адаптеров")
        infos = (AdapterInfo * n.value)()
        for i in range(n.value):
            infos[i].iSize = ct.sizeof(AdapterInfo)
        dll.ADL2_Adapter_AdapterInfo_Get(self.ctx, infos, ct.sizeof(infos))
        self.index, self.name = -1, ""
        for a in infos:
            if a.iVendorID != 1002:
                continue
            act = ct.c_int(0)
            dll.ADL2_Adapter_Active_Get(self.ctx, a.iAdapterIndex, ct.byref(act))
            if act.value:
                self.index, self.name = a.iAdapterIndex, a.strAdapterName.decode(errors="replace").strip()
                break
        if self.index < 0:
            raise RuntimeError("ADL: нет активной карты Radeon")
        sup, en, ver = ct.c_int(0), ct.c_int(0), ct.c_int(0)
        dll.ADL2_Overdrive_Caps(self.ctx, self.index, ct.byref(sup), ct.byref(en), ct.byref(ver))
        self.od_version = ver.value
        self.caps = Caps()
        self.odn = sup.value and ver.value == 7 and \
            dll.ADL2_OverdriveN_Capabilities_Get(self.ctx, self.index, ct.byref(self.caps)) == ADL_OK
        self.nlevels = max(1, min(self.caps.iMaximumNumberOfPerformanceLevels, 16)) if self.odn else 0
        self.offset = 0

    # ------------------------------------------------ ступени частоты
    def _levels(self, mode: int):
        L = self.levels_type(self.nlevels)
        lv = L()
        lv.iSize = self.ct.sizeof(L)
        lv.iMode = mode
        lv.iNumberOfPerformanceLevels = self.nlevels
        rc = self.dll.ADL2_OverdriveN_SystemClocks_Get(self.ctx, self.index, self.ct.byref(lv))
        return lv if rc == ADL_OK else None

    def _set_levels(self, lv, mode: int) -> int:
        lv.iMode = mode
        return self.dll.ADL2_OverdriveN_SystemClocks_Set(self.ctx, self.index, self.ct.byref(lv))

    @staticmethod
    def _top(lv) -> int:
        """Индекс верхней включённой ступени."""
        top = 0
        for i in range(lv.iNumberOfPerformanceLevels):
            if lv.aLevels[i].iEnabled:
                top = i
        return top

    def apply(self, percent: float) -> tuple[str, int]:
        if not self.odn:
            return UNSUPPORTED, 0
        dflt, cur = self._levels(ODN_DEFAULT), self._levels(ODN_CURRENT)
        if dflt is None or cur is None:
            return FAILED, 0
        if percent <= 0:
            return (OK, 0) if self.reset() else (FAILED, 0)
        t = self._top(dflt)
        base = dflt.aLevels[t].iClock                 # единицы: 10 кГц
        new = int(round(base * (1 + percent / 100)))
        hi = self.caps.sEngineClockRange.iMax
        if hi > 0:
            new = min(new, hi)
        if new <= base:
            return LOCKED, 0
        for i in range(cur.iNumberOfPerformanceLevels):   # остальные ступени — заводские
            cur.aLevels[i].iClock = dflt.aLevels[i].iClock
            cur.aLevels[i].iVddc = dflt.aLevels[i].iVddc
            cur.aLevels[i].iEnabled = dflt.aLevels[i].iEnabled
        cur.aLevels[t].iClock = new
        rc = self._set_levels(cur, ODN_MANUAL)
        if rc == ADL_ERR_NO_ADMINISTRATOR:
            return NO_ADMIN, 0
        if rc != ADL_OK:
            return (UNSUPPORTED if rc == ADL_ERR_NOT_SUPPORTED else FAILED), 0
        after = self._levels(ODN_CURRENT)
        if after is None or abs(after.aLevels[t].iClock - new) > 100:      # ±1 МГц
            self.reset()
            return FAILED, 0
        self.offset = (new - base) // 100
        return OK, self.offset

    def reset(self) -> bool:
        if not self.odn:
            return True
        dflt = self._levels(ODN_DEFAULT)
        if dflt is None:
            return False
        if self._set_levels(dflt, ODN_DEFAULT) != ADL_OK:
            dflt = self._levels(ODN_DEFAULT)
            if dflt is None or self._set_levels(dflt, ODN_MANUAL) != ADL_OK:
                return False
        cur, ref = self._levels(ODN_CURRENT), self._levels(ODN_DEFAULT)
        ok = cur is not None and ref is not None and all(
            abs(cur.aLevels[i].iClock - ref.aLevels[i].iClock) <= 100 for i in range(self.nlevels))
        if ok:
            self.offset = 0
        return ok

    def current_offset(self) -> int | None:
        if not self.odn:
            return None
        dflt, cur = self._levels(ODN_DEFAULT), self._levels(ODN_CURRENT)
        if dflt is None or cur is None:
            return None
        t = self._top(dflt)
        return (cur.aLevels[t].iClock - dflt.aLevels[t].iClock) // 100

    def offset_range(self):
        return None

    def max_clock_mhz(self) -> int | None:
        d = self._levels(ODN_DEFAULT) if self.odn else None
        return d.aLevels[self._top(d)].iClock // 100 if d is not None else None

    # ------------------------------------------------ температура, мощность
    def temperature(self) -> int | None:
        v = self.ct.c_int(0)
        fn = getattr(self.dll, "ADL2_OverdriveN_Temperature_Get", None)
        if fn is None or fn(self.ctx, self.index, 1, self.ct.byref(v)) != ADL_OK:
            return None
        return round(v.value / 1000) if v.value > 1000 else v.value

    def power_w(self) -> float | None:
        v = self.ct.c_int(0)
        fn = getattr(self.dll, "ADL2_Overdrive6_CurrentPower_Get", None)
        if fn is None or fn(self.ctx, self.index, 0, self.ct.byref(v)) != ADL_OK:
            return None
        return v.value / 256

    def power_ratio(self) -> float | None:
        w, full = self.power_w(), board_power(self.name)
        return w / full if w is not None and full else None

    def process_vram_mb(self) -> dict[int, float]:
        return {}

    # ------------------------------------------------ лимит мощности (лёгкие игры)
    def set_clock_cap(self, pct: int) -> bool:
        if not self.odn:
            return False
        p = self.Power()
        if self.dll.ADL2_OverdriveN_PowerLimit_Get(self.ctx, self.index, self.ct.byref(p)) != ADL_OK:
            return False
        rng = self.caps.power
        if pct <= 0 or pct >= 100:
            p.iTDPLimit = rng.iDefault
        else:
            p.iTDPLimit = max(rng.iMin, min(rng.iMax, pct - 100))     # -40 = на 40% меньше заводского
        p.iMode = ODN_MANUAL
        if self.dll.ADL2_OverdriveN_PowerLimit_Set(self.ctx, self.index, self.ct.byref(p)) != ADL_OK:
            return False
        chk = self.Power()
        self.dll.ADL2_OverdriveN_PowerLimit_Get(self.ctx, self.index, self.ct.byref(chk))
        return chk.iTDPLimit == p.iTDPLimit

    # ------------------------------------------------ кулер
    def fan_get(self, mode: int = ODN_CURRENT):
        f = self.Fan()
        f.iMode = mode
        fn = getattr(self.dll, "ADL2_OverdriveN_FanControl_Get", None)
        return f if fn is not None and fn(self.ctx, self.index, self.ct.byref(f)) == ADL_OK else None

    def fan_set(self, duty: int | None) -> str:
        """duty None — заводское (авто), иначе 0..100% от диапазона оборотов."""
        if not self.odn:
            return UNSUPPORTED
        fn = getattr(self.dll, "ADL2_OverdriveN_FanControl_Set", None)
        if fn is None:
            return UNSUPPORTED
        if duty is None:
            f = self.fan_get(ODN_DEFAULT)
            if f is None:
                return FAILED
            f.iMode = ODN_DEFAULT
            rc = fn(self.ctx, self.index, self.ct.byref(f))
            if rc != ADL_OK:
                f = self.fan_get(ODN_DEFAULT)
                if f is None:
                    return FAILED
                f.iMode = ODN_MANUAL
                rc = fn(self.ctx, self.index, self.ct.byref(f))
        else:
            f = self.fan_get(ODN_CURRENT)
            if f is None:
                return FAILED
            r = self.caps.fanSpeed
            speed = int(r.iMin + (r.iMax - r.iMin) * duty / 100) if r.iMax > r.iMin else 0
            if speed <= 0:
                return UNSUPPORTED
            f.iMode = ODN_MANUAL
            f.iTargetFanSpeed = speed
            f.iMinFanLimit = speed
            rc = fn(self.ctx, self.index, self.ct.byref(f))
        if rc == ADL_ERR_NO_ADMINISTRATOR:
            return NO_ADMIN
        return OK if rc == ADL_OK else (UNSUPPORTED if rc == ADL_ERR_NOT_SUPPORTED else FAILED)

    def fan_rpm(self) -> list[int]:
        f = self.fan_get(ODN_CURRENT)
        return [f.iCurrentFanSpeed] if f is not None and f.iCurrentFanSpeed > 0 else []

    # ------------------------------------------------ показания для «Монитора»
    def status(self) -> dict:
        """Температура, загрузка, частота, мощность, видеопамять. Чего драйвер не дал — None."""
        ct = self.ct

        class Perf(ct.Structure):
            _fields_ = [(n, ct.c_int) for n in (
                "iCoreClock", "iMemoryClock", "iDCEFClock", "iGFXClock", "iUVDClock", "iVCEClock",
                "iGPUActivityPercent", "iCurrentCorePerformanceLevel", "iCurrentMemoryPerformanceLevel",
                "iCurrentDCEFPerformanceLevel", "iCurrentGFXPerformanceLevel", "iUVDPerformanceLevel",
                "iVCEPerformanceLevel", "iCurrentBusSpeed", "iCurrentBusLanes", "iMaximumBusLanes", "iVDDC",
                "iVDDCI")] + [("_pad", ct.c_int * 32)]

        class Mem(ct.Structure):
            _fields_ = [("iMemorySize", ct.c_longlong), ("strMemoryType", ct.c_char * 256),
                        ("iMemoryBandwidth", ct.c_longlong)]
        d = {"name": self.name, "temp": self.temperature(), "util": None, "clock": None,
             "clock_max": self.max_clock_mhz() if self.odn else None, "power": self.power_w(), "power_limit": None,
             "mem_used": None, "mem_total": None}
        perf = Perf()
        fn = getattr(self.dll, "ADL2_OverdriveN_PerformanceStatus_Get", None)
        if fn is not None and self.odn and fn(self.ctx, self.index, ct.byref(perf)) == ADL_OK:
            d["util"] = float(perf.iGPUActivityPercent)
            d["clock"] = perf.iCoreClock / 100 if perf.iCoreClock else None
            d["mem_clock"] = perf.iMemoryClock / 100 if perf.iMemoryClock else None
        used = ct.c_int(0)
        fn = getattr(self.dll, "ADL2_Adapter_VRAMUsage_Get", None)
        if fn is not None and fn(self.ctx, self.index, ct.byref(used)) == ADL_OK and used.value > 0:
            d["mem_used"] = float(used.value)
        mem = Mem()
        fn = getattr(self.dll, "ADL2_Adapter_MemoryInfo_Get", None)
        if fn is not None and fn(self.ctx, self.index, ct.byref(mem)) == ADL_OK and mem.iMemorySize > 0:
            d["mem_total"] = mem.iMemorySize / (1024 * 1024)
        full = board_power(self.name)
        if full and self.odn:
            p = self.Power()
            if self.dll.ADL2_OverdriveN_PowerLimit_Get(self.ctx, self.index, ct.byref(p)) == ADL_OK:
                d["power_limit"] = full * (1 + p.iTDPLimit / 100)
        for k in ("temp", "power"):
            if d[k] is not None:
                d[k] = float(d[k])
        return d

    def diagnostics(self) -> str:
        if not self.odn:
            return f"{self.name}: Overdrive версии {self.od_version} — пока не поддерживается (нужен OverdriveN, версия 7)"
        c = self.caps
        d, cur, f = self._levels(ODN_DEFAULT), self._levels(ODN_CURRENT), self.fan_get()
        lv = (lambda x: [(x.aLevels[i].iClock // 100, x.aLevels[i].iVddc, x.aLevels[i].iEnabled)
                         for i in range(x.iNumberOfPerformanceLevels)] if x is not None else "-")
        p = self.Power()
        self.dll.ADL2_OverdriveN_PowerLimit_Get(self.ctx, self.index, self.ct.byref(p))
        return (f"{self.name}: OverdriveN, ступеней {c.iMaximumNumberOfPerformanceLevels}, "
                f"частота {c.sEngineClockRange.iMin // 100}..{c.sEngineClockRange.iMax // 100} МГц, "
                f"заводские {lv(d)}, сейчас {lv(cur)}, мощность {c.power.iMin}..{c.power.iMax}% "
                f"(сейчас {p.iTDPLimit}%, {self.power_w()} Вт), кулер {c.fanSpeed.iMin}..{c.fanSpeed.iMax} "
                f"(режим {f.iMode if f else '-'}, обороты {f.iCurrentFanSpeed if f else '-'}), "
                f"температура {self.temperature()}°C")


_ADL: AdlOdn | None = None
_ADL_TRIED = False


def adl() -> AdlOdn | None:
    """Одна сессия ADL на всю программу (разгон и кулер используют её вместе)."""
    global _ADL, _ADL_TRIED
    if not _ADL_TRIED:
        _ADL_TRIED = True
        if sys.platform == "win32":
            try:
                _ADL = AdlOdn()
            except Exception as e:  # noqa: BLE001
                log.info("ADL недоступен: %s", e)
    return _ADL


def linux_card() -> AmdSysfs | None:
    devs = amd_devices()
    return AmdSysfs(devs[0]) if devs else None

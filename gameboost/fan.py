"""Управление кулером: Авто, Низкий, Средний, Максимум (100%).

У ноутбуков вентиляторами обычно командует прошивка, и единого способа ими управлять нет. Поддерживаем то,
что реально бывает:
  * ThinkPad: /proc/acpi/ibm/fan (нужен параметр thinkpad_acpi fan_control=1);
  * HP (hp-wmi): только Авто и Максимум;
  * любой датчик Linux с ручным ШИМ: /sys/class/hwmon/*/pwmN + pwmN_enable (Dell, ASUS, многие ПК);
  * вентиляторы видеокарты NVIDIA через драйвер (в основном настольные карты).
Менять обороты можно только с правами администратора; на Linux это делает помощник из пакета .deb (roothelper).
"""
from __future__ import annotations

import ctypes
import glob
import json
import logging
import os
import sys
from pathlib import Path

log = logging.getLogger("gameboost.fan")

AUTO, LOW, MEDIUM, MAX = 0, 1, 2, 3
NAMES = {AUTO: "Auto", LOW: "Low", MEDIUM: "Medium", MAX: "Max"}
DUTY = {LOW: 35, MEDIUM: 60, MAX: 100}           # проценты оборотов
OK, NO_ADMIN, UNSUPPORTED, FAILED = "ok", "admin", "unsupported", "failed"

# Предохранитель: на «Низком» и «Среднем» при таком нагреве кулер сам уходит в Авто
SAFE_GPU_C = 83
SAFE_CPU_C = 90

HWMON = "/sys/class/hwmon"
THINKPAD_PROC = "/proc/acpi/ibm/fan"
STATE_FILE = "/run/playboosted-fan.json"         # исходные режимы ШИМ (пишет помощник от root; очищается при перезагрузке)
THINKPAD_CONF = "/etc/modprobe.d/playboosted-thinkpad.conf"
THINKPAD_OPTION = "options thinkpad_acpi fan_control=1\n"


def _read(path: str) -> str | None:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except OSError:
        return None


def _write(path: str, value: str) -> bool:
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(value)
        return True
    except OSError as e:
        log.info("fan write %s=%s: %s", path, value, e)
        return False


class Backend:
    kind = ""
    name = ""
    levels: tuple[int, ...] = (AUTO, LOW, MEDIUM, MAX)

    def apply(self, level: int) -> str:              # вызывается с правами администратора
        raise NotImplementedError

    def matches(self, level: int) -> bool | None:    # читает текущее состояние без прав; None = не узнать
        return None

    def rpm(self) -> list[int]:
        return []


class ThinkpadFan(Backend):
    kind = "thinkpad"
    name = "ThinkPad"
    WRITE = {AUTO: "level auto", LOW: "level 2", MEDIUM: "level 4", MAX: "level full-speed"}
    READ = {AUTO: ("auto",), LOW: ("2",), MEDIUM: ("4",), MAX: ("full-speed", "disengaged")}

    def __init__(self, proc: str = THINKPAD_PROC):
        self.proc = proc

    @staticmethod
    def detect(proc: str = THINKPAD_PROC) -> "ThinkpadFan | None | str":
        txt = _read(proc)
        if txt is None:
            return None
        if "commands:" in txt and "level" in txt.split("commands:", 1)[1]:
            return ThinkpadFan(proc)
        return "thinkpad_locked"                    # модуль загружен без fan_control=1

    def _field(self, key: str) -> str | None:
        for line in (_read(self.proc) or "").splitlines():
            k, _, v = line.partition(":")
            if k.strip() == key:
                return v.strip()
        return None

    def apply(self, level: int) -> str:
        return OK if _write(self.proc, self.WRITE[level]) else FAILED

    def matches(self, level: int) -> bool | None:
        v = self._field("level")
        return None if v is None else v in self.READ[level]

    def rpm(self) -> list[int]:
        v = self._field("speed")
        return [int(v)] if v and v.isdigit() else []


class HpFan(Backend):
    """hp-wmi: pwm1_enable 0 = полные обороты, 2 = автоматически. Промежуточных ступеней нет."""
    kind = "hp"
    name = "HP"
    levels = (AUTO, MAX)

    def __init__(self, hw: str):
        self.hw = hw

    def apply(self, level: int) -> str:
        if level not in self.levels:
            return UNSUPPORTED
        return OK if _write(f"{self.hw}/pwm1_enable", "0" if level == MAX else "2") else FAILED

    def matches(self, level: int) -> bool | None:
        v = _read(f"{self.hw}/pwm1_enable")
        return None if v is None else (v == "0") == (level == MAX)

    def rpm(self) -> list[int]:
        return _fan_inputs(self.hw)


class HwmonPwm(Backend):
    """Обычный ШИМ Linux: pwmN_enable = 1 ручной режим, pwmN = 0..255. В Авто возвращаем исходный режим."""
    kind = "hwmon"

    def __init__(self, channels: list[tuple[str, int]], chips: list[str], state_file: str = STATE_FILE):
        self.channels = channels                     # (папка hwmon, номер N)
        self.name = ", ".join(sorted(set(chips))) or "hwmon"
        self.state_file = state_file

    def _orig(self) -> dict:
        try:
            return json.loads(Path(self.state_file).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def apply(self, level: int) -> str:
        orig = self._orig()
        ok = True
        for hw, n in self.channels:
            en, pwm = f"{hw}/pwm{n}_enable", f"{hw}/pwm{n}"
            key = f"{os.path.realpath(hw)}:{n}"
            if level == AUTO:
                back = orig.pop(key, None)
                ok &= _write(en, back if back and back != "1" else "2")
            else:
                cur = _read(en)
                if key not in orig and cur and cur != "1":
                    orig[key] = cur                  # запоминаем, как было до нас
                ok &= _write(en, "1") and _write(pwm, str(round(DUTY[level] * 255 / 100)))
        try:
            Path(self.state_file).write_text(json.dumps(orig), encoding="utf-8")
        except OSError:
            pass
        return OK if ok else FAILED

    def matches(self, level: int) -> bool | None:
        res = None
        for hw, n in self.channels:
            en, pwm = _read(f"{hw}/pwm{n}_enable"), _read(f"{hw}/pwm{n}")
            if en is None:
                continue
            if level == AUTO:
                good = en != "1"
            else:
                try:
                    good = en == "1" and abs(int(pwm or -999) - round(DUTY[level] * 255 / 100)) <= 40
                except ValueError:
                    good = False
            if not good:
                return False
            res = True
        return res

    def rpm(self) -> list[int]:
        out: list[int] = []
        for hw in dict.fromkeys(h for h, _ in self.channels):
            out += _fan_inputs(hw)
        return out


class NvmlFans(Backend):
    """Вентиляторы видеокарты NVIDIA (у ноутбуков их обычно нет: там кулером управляет ноутбук)."""
    kind = "nvml"

    def __init__(self, lib, handle, count: int, name: str):
        self.lib, self.handle, self.count = lib, handle, count
        self.name = f"NVIDIA {name}".strip()

    @staticmethod
    def detect(lib=None) -> "NvmlFans | None":
        try:
            from . import gpuoc
            lib = lib or gpuoc._load_nvml()
            dev = gpuoc.NvmlOC(lib)
            n = ctypes.c_uint(0)
            fn = getattr(lib, "nvmlDeviceGetNumFans", None)
            if fn is None or fn(dev.handle, ctypes.byref(n)) != 0 or n.value == 0:
                return None
            if getattr(lib, "nvmlDeviceSetFanSpeed_v2", None) is None:
                return None
            return NvmlFans(lib, dev.handle, int(n.value), dev.name)
        except Exception:  # noqa: BLE001
            return None

    def apply(self, level: int) -> str:
        rcs = []
        for i in range(self.count):
            if level == AUTO:
                rcs.append(self.lib.nvmlDeviceSetDefaultFanSpeed_v2(self.handle, ctypes.c_uint(i)))
            else:
                rcs.append(self.lib.nvmlDeviceSetFanSpeed_v2(self.handle, ctypes.c_uint(i), ctypes.c_uint(DUTY[level])))
        if all(rc == 0 for rc in rcs):
            return OK
        if any(rc == 4 for rc in rcs):               # NVML_ERROR_NO_PERMISSION
            return NO_ADMIN
        if any(rc == 3 for rc in rcs):               # NVML_ERROR_NOT_SUPPORTED
            return UNSUPPORTED
        return FAILED


class AmdAdlFan(Backend):
    """Windows, Radeon Polaris/Vega: кулер через драйвер (ADL OverdriveN), как в Wattman."""
    kind = "amd"

    def __init__(self, dev):
        self.dev = dev
        self.name = dev.name

    @staticmethod
    def detect():
        try:
            from . import amd
            a = amd.adl()
            if a is not None and a.odn and a.caps.fanSpeed.iMax > a.caps.fanSpeed.iMin > -1:
                return AmdAdlFan(a)
        except Exception:  # noqa: BLE001
            pass
        return None

    def apply(self, level: int) -> str:
        return self.dev.fan_set(None if level == AUTO else DUTY[level])

    def rpm(self) -> list[int]:
        return self.dev.fan_rpm()


def _fan_inputs(hw: str) -> list[int]:
    out = []
    for f in sorted(glob.glob(f"{hw}/fan*_input")):
        v = _read(f)
        if v and v.lstrip("-").isdigit():
            out.append(int(v))
    return out


def detect(hwmon: str = HWMON, proc: str = THINKPAD_PROC, nvml=True, state_file: str = STATE_FILE):
    """Ищем, чем можно управлять. Возвращает (backend или None, подсказка почему нельзя)."""
    hint = ""
    if sys.platform.startswith("linux") or hwmon != HWMON:
        tp = ThinkpadFan.detect(proc)
        if isinstance(tp, ThinkpadFan):
            return tp, ""
        if tp == "thinkpad_locked":
            hint = "thinkpad_reboot" if os.path.exists(THINKPAD_CONF) else "thinkpad"
        channels, chips = [], []
        for hw in sorted(glob.glob(f"{hwmon}/hwmon*")):
            chip = _read(f"{hw}/name") or ""
            if chip == "hp" and os.path.exists(f"{hw}/pwm1_enable"):
                return HpFan(hw), ""
            if chip in ("thinkpad", "nvme", "acpitz", "coretemp", "k10temp"):
                continue
            for en in sorted(glob.glob(f"{hw}/pwm[0-9]_enable")):
                n = int(Path(en).name[3])
                if os.path.exists(f"{hw}/pwm{n}"):
                    channels.append((hw, n))
                    chips.append(chip)
        gpu = [(c, ch) for c, ch in zip(channels, chips) if ch in ("amdgpu", "radeon", "nouveau")]
        if gpu:                                     # ПК с Radeon: крутим вентиляторы видеокарты, а не процессора
            channels, chips = [c for c, _ in gpu], [ch for _, ch in gpu]
        if channels:
            return HwmonPwm(channels, chips, state_file), ""
    if nvml:
        nv = NvmlFans.detect(None if nvml is True else nvml)
        if nv is not None:
            return nv, ""
    if sys.platform == "win32":
        a = AmdAdlFan.detect()
        if a is not None:
            return a, ""
    return None, hint


class FanControl:
    """То, чем пользуется движок: уровень, обороты, применение (сам или через помощника)."""

    def __init__(self, backend: Backend | None, hint: str = "", via_helper: bool = False):
        self.backend = backend
        self.hint = hint
        self.via_helper = via_helper
        self.available = backend is not None
        self.name = backend.name if backend else ""
        self.levels = backend.levels if backend else ()
        # вентилятор самой видеокарты: без её температуры «Низкий» и «Средний» держать нельзя
        self.on_gpu = backend is not None and (backend.kind in ("nvml", "amd") or any(
            c in backend.name for c in ("amdgpu", "radeon", "nouveau")))

    def apply(self, level: int) -> str:
        if self.backend is None:
            return UNSUPPORTED
        if level not in self.levels:
            return UNSUPPORTED
        if self.via_helper:
            from . import roothelper
            return roothelper.fan(level)
        if sys.platform.startswith("linux") and hasattr(os, "geteuid") and os.geteuid() != 0 \
                and self.backend.kind != "nvml":
            return NO_ADMIN
        try:
            return self.backend.apply(level)
        except PermissionError:
            return NO_ADMIN
        except Exception:  # noqa: BLE001
            log.exception("fan apply")
            return FAILED

    def drifted(self, level: int) -> bool:
        """Прошивка вернула своё (некоторые ноутбуки так делают): надо применить ещё раз."""
        try:
            return self.backend is not None and self.backend.matches(level) is False
        except Exception:  # noqa: BLE001
            return False

    def rpm(self) -> list[int]:
        try:
            return self.backend.rpm() if self.backend else []
        except Exception:  # noqa: BLE001
            return []


def create() -> FanControl:
    backend, hint = detect()
    via = False
    if backend is not None and sys.platform.startswith("linux") and backend.kind != "nvml":
        from . import roothelper
        via = roothelper.available()
    if backend is not None and backend.kind == "nvml" and sys.platform.startswith("linux"):
        from . import roothelper
        via = roothelper.available()
    return FanControl(backend, hint, via)


def enable_thinkpad(conf: str = THINKPAD_CONF, proc: str = THINKPAD_PROC, run=None) -> str:
    """От root: разрешить управление кулером ThinkPad. Записываем параметр модуля (переживёт перезагрузку) и пробуем
    перезагрузить модуль, чтобы заработало сразу. "ok" — уже работает, "reboot" — после перезагрузки, "failed"."""
    import subprocess
    if isinstance(ThinkpadFan.detect(proc), ThinkpadFan):
        return OK
    try:
        Path(conf).parent.mkdir(parents=True, exist_ok=True)
        Path(conf).write_text(THINKPAD_OPTION, encoding="utf-8")
    except OSError as e:
        log.warning("thinkpad conf: %s", e)
        return FAILED
    run = run or (lambda cmd: subprocess.run(cmd, capture_output=True, timeout=20).returncode)
    try:
        if run(["modprobe", "-r", "thinkpad_acpi"]) == 0:
            run(["modprobe", "thinkpad_acpi"])
    except Exception:  # noqa: BLE001
        pass
    return OK if isinstance(ThinkpadFan.detect(proc), ThinkpadFan) else "reboot"

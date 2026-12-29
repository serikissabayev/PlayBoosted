"""Linux: маленький помощник с правами root для трёх действий — разгон GPU, кулер и лимит частоты процессора.

Сама программа работает от обычного пользователя. Пакет .deb ставит правило polkit, которое разрешает
активному пользователю запускать ТОЛЬКО этот помощник без пароля. Помощник принимает строго ограниченные
аргументы (процент разгона из фиксированного списка, уровень кулера 0..3, лимит процессора 5..100), поэтому сделать через него
что-то ещё нельзя. Пароль нужен только один раз, если человек включает разгон Radeon или кулер ThinkPad: это меняет
параметры загрузки драйвера (отдельный помощник pb-setup). Окно программы не перезапускается от root.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys

HELPER = "/opt/playboosted/pb-helper"
SETUP = "/opt/playboosted/pb-setup"             # меняет параметры загрузки: система спросит пароль
SETUP_CMDS = ("amd-od-enable", "fan-enable")
POLICY = "/usr/share/polkit-1/actions/com.playboosted.helper.policy"
ALLOWED_OC = (0, 3, 5, 7, 10)
TIMEOUT_S = 45


def available() -> bool:
    """Помощник установлен и нужен (мы не root)."""
    if not sys.platform.startswith("linux") or not hasattr(os, "geteuid") or os.geteuid() == 0:
        return False
    return os.path.exists(HELPER) and os.path.exists(POLICY) and bool(shutil.which("pkexec"))


def call(*args: str, timeout: float = TIMEOUT_S) -> tuple[int, str]:
    """Запуск помощника. Возвращает (код выхода, первая строка вывода). 126/127 = polkit отказал."""
    try:
        r = subprocess.run(["pkexec", SETUP if args[0] in SETUP_CMDS else HELPER, *args], capture_output=True, text=True, timeout=timeout,
                           stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return 126, ""
    except OSError:
        return 127, ""
    lines = (r.stdout or "").strip().splitlines()
    return r.returncode, lines[-1] if lines else ""


def oc(percent: int) -> tuple[str, int]:
    """Разгон через помощника: ("ok"|"admin"|"unsupported"|"failed"|"locked", смещение МГц)."""
    rc, out = call("oc", str(int(percent)))
    if rc in (126, 127):
        return "admin", 0
    parts = out.split()
    if rc == 0 and len(parts) == 2 and parts[0] in ("ok", "admin", "unsupported", "failed", "locked"):
        try:
            return parts[0], int(parts[1])
        except ValueError:
            pass
    return "failed", 0


def fan(level: int) -> str:
    """Кулер через помощника: "ok" | "admin" | "unsupported" | "failed"."""
    rc, out = call("fan", str(int(level)))
    if rc in (126, 127):
        return "admin"
    return out if rc == 0 and out in ("ok", "unsupported", "failed") else "failed"


def fan_enable() -> str:
    """ThinkPad: включить управление кулером. "ok" | "reboot" | "admin" | "failed"."""
    rc, out = call("fan-enable", "1", timeout=200)
    if rc in (126, 127):
        return "admin"
    return out if rc == 0 and out in ("ok", "reboot") else "failed"


def clock_cap(pct: int) -> bool:
    """Ограничение частоты видеокарты: 0 = снять, 40..99 = процент от максимальной."""
    rc, out = call("clock", str(int(pct)))
    return rc == 0 and out == "ok"


def amd_overdrive_enable() -> str:
    """Radeon на Linux: включить разгон в системе. "reboot" | "ok" | "admin" | "failed". Долго: пересобирается initramfs."""
    rc, out = call("amd-od-enable", "1", timeout=200)
    if rc in (126, 127):
        return "admin"
    return out if rc == 0 and out in ("ok", "reboot") else "failed"


def cpu_max(pct: int) -> bool:
    rc, out = call("cpu-max", str(int(pct)))
    return rc == 0 and out.startswith("ok")


# ---------------------------------------------------------------- сторона root
def main(argv: list[str], setup: bool = False) -> int:
    """Точка входа помощника: PlayBoosted --root-helper oc <0|3|5|7|10>  |  cpu-max <5..100>.
    setup=True (--root-setup, с паролем) принимает только параметры загрузки, обычный помощник их не принимает."""
    if not hasattr(os, "geteuid") or os.geteuid() != 0:
        print("failed 0")
        return 3
    if len(argv) != 2 or not argv[1].isdigit() or len(argv[1]) > 3:
        return 2
    cmd, val = argv[0], int(argv[1])
    if (cmd in SETUP_CMDS) != setup:
        return 2
    if cmd == "oc":
        if val not in ALLOWED_OC:
            return 2
        from . import gpuoc
        try:
            dev = gpuoc.root_device()
        except Exception:  # noqa: BLE001
            print("unsupported 0")
            return 0
        if not hasattr(dev, "apply"):
            print("locked 0")
            return 0
        if val == 0:
            dev._dirty = True                        # требуем настоящий успешный сброс, а не «и так ноль»
            ok = dev.reset()
            cur = dev.current_offset()
            print("ok 0" if ok else f"failed {cur if cur is not None else 0}")
            return 0
        code, off = dev.apply(val)
        print(f"{code} {off}")
        return 0
    if cmd == "fan":
        if not 0 <= val <= 3:
            return 2
        from . import fan as fanmod
        backend, _hint = fanmod.detect()
        if backend is None:
            print("unsupported")
            return 0
        code = backend.apply(val)
        print(code if code in ("ok", "unsupported") else "failed")
        return 0
    if cmd == "clock":
        if not (val == 0 or 40 <= val <= 99):
            return 2
        from . import gpuoc
        try:
            dev = gpuoc.root_device()
        except Exception:  # noqa: BLE001
            print("unsupported")
            return 0
        print("ok" if dev.set_clock_cap(val) else "failed")
        return 0
    if cmd == "amd-od-enable":
        if val != 1:
            return 2
        from . import amd
        print(amd.enable_overdrive())
        return 0
    if cmd == "fan-enable":
        if val != 1:
            return 2
        from . import fan as fanmod
        print(fanmod.enable_thinkpad())
        return 0
    if cmd == "cpu-max":
        if not 5 <= val <= 100:
            return 2
        from .power import LinuxPower
        ok, msg = LinuxPower()._cpu_direct(val)
        print("ok" if ok and "skipped" not in msg else "failed")
        return 0
    return 2

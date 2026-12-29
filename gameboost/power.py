"""Управление питанием Windows.

Режим питания (Best Power Efficiency / Balanced / Best Performance) задаётся через
"power mode overlay" (powrprof.PowerSetActiveOverlayScheme), максимальное состояние
процессора, через powercfg (PROCTHROTTLEMAX).
"""
from __future__ import annotations

import ctypes
import logging
import os
import shutil
import subprocess
import sys
import uuid
from dataclasses import dataclass

from . import linux
from .i18n import tr
from .safeenv import sysexe

log = logging.getLogger("gameboost.power")

OVERLAY_EFFICIENCY = "961cc777-2547-4f9d-8174-7d86181b8a7a"   # Best Power Efficiency
OVERLAY_BALANCED = "00000000-0000-0000-0000-000000000000"     # Balanced
OVERLAY_PERFORMANCE = "ded574b5-45a0-4f42-8737-46345c09c238"  # Best Performance

SUB_PROCESSOR = "54533251-82be-4824-96c1-47b60b740d00"
PROCTHROTTLEMAX = "bc5038f7-23e0-4960-96da-33abaf5935ec"

OVERLAY_NAMES = {
    OVERLAY_EFFICIENCY: "Best Power Efficiency",
    OVERLAY_BALANCED: "Balanced",
    OVERLAY_PERFORMANCE: "Best Performance",
}


@dataclass(frozen=True)
class Profile:
    name: str
    overlay: str
    cpu_ac: int
    cpu_dc: int

    def describe(self) -> str:
        return tr("{overlay} · CPU {ac}% (сеть) / {dc}% (батарея)",
                  overlay=OVERLAY_NAMES.get(self.overlay, self.overlay), ac=self.cpu_ac, dc=self.cpu_dc)


class PowerBackend:
    verify_sec = 10.0        # как часто сверять режим с системой

    def apply(self, profile: Profile) -> tuple[bool, str]:
        raise NotImplementedError

    def current_overlay(self) -> str | None:
        return None

    def cpu_limits(self) -> tuple[int, int] | None:
        """Какой лимит процессора стоит в системе: (от сети, от батареи), %. None, если не узнать."""
        return None

    def diagnostics(self) -> str:
        return ""


class DryRunPower(PowerBackend):
    """Ничего не меняет, только запоминает. Для тестов и режима --dry-run."""

    def __init__(self):
        self.history: list[Profile] = []
        self.fail = False

    def apply(self, profile):
        if self.fail:
            return False, tr("dry-run: имитация ошибки")
        self.history.append(profile)
        log.info("DRY-RUN apply %s", profile.describe())
        return True, "dry-run"

    def current_overlay(self):
        return self.history[-1].overlay if self.history else None

    def diagnostics(self):
        return tr("dry-run: питание не меняется")


class _GUID(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_uint32), ("Data2", ctypes.c_uint16),
                ("Data3", ctypes.c_uint16), ("Data4", ctypes.c_ubyte * 8)]

    @classmethod
    def from_str(cls, s: str) -> "_GUID":
        g = cls()
        ctypes.memmove(ctypes.byref(g), uuid.UUID(s).bytes_le, 16)
        return g

    def to_str(self) -> str:
        return str(uuid.UUID(bytes_le=bytes(self)))


_ENDING = False


def mark_session_ending() -> None:
    global _ENDING
    _ENDING = True


def session_ending() -> bool:
    """Идёт выход из сеанса / выключение / перезагрузка: запускать powercfg уже нельзя (ошибка 0xc0000142)."""
    if _ENDING:
        return True
    if sys.platform == "win32":
        try:
            return bool(ctypes.windll.user32.GetSystemMetrics(0x2000))  # SM_SHUTTINGDOWN
        except Exception:  # noqa: BLE001
            return False
    return False


def _run(args: list[str], timeout: int = 20) -> subprocess.CompletedProcess:
    if session_ending():
        return subprocess.CompletedProcess(args, 1, "", "session ending")
    flags = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW
    return subprocess.run([sysexe(args[0]), *args[1:]], capture_output=True, text=True, timeout=timeout,
                          creationflags=flags, errors="replace")


class WindowsPower(PowerBackend):
    verify_sec = 2.0         # здесь это быстрый вызов функции, а не запуск программы

    def __init__(self):
        self._powrprof = ctypes.WinDLL("powrprof.dll")  # type: ignore[attr-defined]
        self._overlay_ok = hasattr(self._powrprof, "PowerSetActiveOverlayScheme")

    # --- overlay ---
    def _set_overlay(self, guid: str) -> tuple[bool, str]:
        if self._overlay_ok:
            g = _GUID.from_str(guid)
            fn = self._powrprof.PowerSetActiveOverlayScheme
            fn.restype = ctypes.c_uint32
            rc = fn(g)  # GUID передаётся по значению, как в описании функции
            if rc == 0:
                return True, "overlay ok"
            log.warning("PowerSetActiveOverlayScheme rc=%s, пробую powercfg", rc)
        alias = {OVERLAY_PERFORMANCE: "OVERLAY_SCHEME_MAX", OVERLAY_EFFICIENCY: "OVERLAY_SCHEME_MIN",
                 OVERLAY_BALANCED: "OVERLAY_SCHEME_NONE"}.get(guid)
        if alias:
            r = _run(["powercfg", "/overlaysetactive", alias])
            if r.returncode == 0:
                return True, "overlay ok (powercfg)"
            return False, f"overlay: {r.stderr.strip() or r.stdout.strip()}"
        return False, tr("overlay недоступен")

    def current_overlay(self) -> str | None:
        try:
            if not hasattr(self._powrprof, "PowerGetActualOverlayScheme"):
                return None
            g = _GUID()
            fn = self._powrprof.PowerGetActualOverlayScheme
            fn.restype = ctypes.c_uint32
            rc = fn(ctypes.byref(g))
            return g.to_str() if rc == 0 else None
        except Exception:  # noqa: BLE001
            return None

    # --- лимит процессора ---
    def cpu_limits(self):
        """Читаем через функции Windows: вывод powercfg переведён на язык системы."""
        try:
            fns = self._powrprof.PowerGetActiveScheme, self._powrprof.PowerReadACValueIndex, \
                self._powrprof.PowerReadDCValueIndex
            scheme = ctypes.POINTER(_GUID)()
            if fns[0](None, ctypes.byref(scheme)) != 0:
                return None
            sub, item = _GUID.from_str(SUB_PROCESSOR), _GUID.from_str(PROCTHROTTLEMAX)
            out = []
            for fn in fns[1:]:
                v = ctypes.c_uint32(0)
                if fn(None, scheme, ctypes.byref(sub), ctypes.byref(item), ctypes.byref(v)) != 0:
                    return None
                out.append(max(5, min(100, int(v.value))))
            free = ctypes.WinDLL("kernel32").LocalFree
            free.argtypes = [ctypes.c_void_p]
            free(ctypes.cast(scheme, ctypes.c_void_p))
            return out[0], out[1]
        except Exception:  # noqa: BLE001
            return None

    def _set_cpu_max(self, ac: int, dc: int) -> tuple[bool, str]:
        ac = max(5, min(100, int(ac)))
        dc = max(5, min(100, int(dc)))
        msgs = []
        ok = True
        for cmd, val in (("/setacvalueindex", ac), ("/setdcvalueindex", dc)):
            r = _run(["powercfg", cmd, "SCHEME_CURRENT", "SUB_PROCESSOR", "PROCTHROTTLEMAX", str(val)])
            if r.returncode != 0:
                ok = False
                msgs.append((r.stderr or r.stdout).strip())
        r = _run(["powercfg", "/setactive", "SCHEME_CURRENT"])
        if r.returncode != 0:
            ok = False
            msgs.append((r.stderr or r.stdout).strip())
        return ok, "; ".join(m for m in msgs if m) or "cpu ok"

    def apply(self, profile: Profile) -> tuple[bool, str]:
        try:
            ok1, m1 = self._set_cpu_max(profile.cpu_ac, profile.cpu_dc)
            ok2, m2 = self._set_overlay(profile.overlay)  # overlay после setactive, иначе сбросится
            return ok1 and ok2, f"{m1}; {m2}"
        except Exception as e:  # noqa: BLE001
            log.exception("apply failed")
            return False, f"{type(e).__name__}: {e}"

    def diagnostics(self) -> str:
        out = []
        try:
            cur = self.current_overlay()
            out.append(tr("Активный overlay: {name}", name=OVERLAY_NAMES.get(cur, cur)))
            out.append(_run(["powercfg", "/getactivescheme"]).stdout.strip())
            q = _run(["powercfg", "/q", "SCHEME_CURRENT", "SUB_PROCESSOR", "PROCTHROTTLEMAX"]).stdout
            out.append("\n".join(l for l in q.splitlines() if l.strip()))
        except Exception as e:  # noqa: BLE001
            out.append(tr("Ошибка диагностики: {e}", e=e))
        return "\n".join(out)


class LinuxPower(PowerBackend):
    """Ubuntu и др.: режим питания через power-profiles-daemon (powerprofilesctl), лимит процессора через sysfs.
    Лимит процессора пишется в /sys и без root недоступен: тогда он тихо пропускается, режим питания работает."""
    PROFILE = {OVERLAY_PERFORMANCE: "performance", OVERLAY_BALANCED: "balanced", OVERLAY_EFFICIENCY: "power-saver"}
    REVERSE = {v: k for k, v in PROFILE.items()}

    def __init__(self, sysfs: str = "/sys/devices/system/cpu"):
        self.sysfs = sysfs
        self.no_performance = False
        self.ppctl = shutil.which("powerprofilesctl")

    # --- режим питания
    def _has_performance(self) -> bool:
        """Есть ли режим performance на этой машине. Список не прочитался: считаем, что есть (пусть повторит)."""
        r = _run([self.ppctl, "list"])
        return r.returncode != 0 or not r.stdout.strip() or "performance:" in r.stdout

    def _set_profile(self, guid: str) -> tuple[bool, str]:
        name = self.PROFILE.get(guid)
        if not name:
            return False, tr("overlay недоступен")
        if self.ppctl:
            r = _run([self.ppctl, "set", name])
            if r.returncode == 0:
                return True, f"profile {name}"
            if name == "performance" and not self._has_performance():      # машина его не умеет, ближайшее: balanced
                self.no_performance = True
                if _run([self.ppctl, "set", "balanced"]).returncode == 0:
                    return True, "profile balanced (no performance)"
            return False, f"powerprofilesctl: {(r.stderr or r.stdout).strip()}"
        gov = {"performance": "performance", "balanced": "schedutil", "power-saver": "powersave"}[name]
        ok = self._write_all("cpufreq/scaling_governor", gov)
        return ok, f"governor {gov}" if ok else tr("нет powerprofilesctl и нет прав root")

    def current_overlay(self) -> str | None:
        if self.ppctl:
            r = _run([self.ppctl, "get"])
            if r.returncode == 0:
                return self.REVERSE.get(r.stdout.strip())
        return None

    def cpu_limits(self):
        v = linux.read_num(os.path.join(self.sysfs, "intel_pstate", "max_perf_pct"))
        if v is None:
            for c in self._cpus():
                cur = linux.read_num(os.path.join(c, "cpufreq", "scaling_max_freq"))
                top = linux.read_num(os.path.join(c, "cpufreq", "cpuinfo_max_freq"))
                if cur and top:
                    v = cur * 100 / top
                    break
        if v is None:
            return None
        pct = max(5, min(100, round(v)))
        return pct, pct                      # в Linux лимит один на сеть и батарею

    # --- лимит процессора
    def _cpus(self) -> list[str]:
        import glob
        return sorted(glob.glob(os.path.join(self.sysfs, "cpu[0-9]*")))

    def _write_all(self, rel: str, value: str) -> bool:
        wrote = False
        for c in self._cpus():
            p = os.path.join(c, rel)
            if os.path.exists(p):
                try:
                    with open(p, "w") as f:
                        f.write(value)
                    wrote = True
                except OSError:
                    return False
        return wrote

    def _set_cpu_max(self, pct: int) -> tuple[bool, str]:
        """Лимит процессора: сами, а если нет прав — через помощника с правами root (ставится пакетом .deb)."""
        pct = max(5, min(100, int(pct)))
        ok, msg = self._cpu_direct(pct)
        if "skipped" in msg:
            from . import roothelper
            if roothelper.available():
                if getattr(self, "_helper_pct", None) == pct or roothelper.cpu_max(pct):
                    self._helper_pct = pct
                    return True, f"cpu max {pct}% (helper)"
        return ok, msg

    def _cpu_direct(self, pct: int) -> tuple[bool, str]:
        pct = max(5, min(100, int(pct)))
        ip = os.path.join(self.sysfs, "intel_pstate", "max_perf_pct")
        try:
            if os.path.exists(ip):
                with open(ip, "w") as f:
                    f.write(str(pct))
                return True, f"max_perf_pct {pct}"
        except OSError as e:
            return True, f"cpu limit skipped ({e.strerror or e})"
        done = False
        for c in self._cpus():
            mx = linux.read_num(os.path.join(c, "cpufreq", "cpuinfo_max_freq"))
            tgt = os.path.join(c, "cpufreq", "scaling_max_freq")
            if mx is None or not os.path.exists(tgt):
                continue
            try:
                with open(tgt, "w") as f:
                    f.write(str(int(mx * pct / 100)))
                done = True
            except OSError as e:
                return True, f"cpu limit skipped ({e.strerror or e})"
        return True, f"scaling_max_freq {pct}%" if done else "cpu limit unavailable"

    def apply(self, profile: Profile) -> tuple[bool, str]:
        try:
            plugged = True
            try:
                import psutil
                b = psutil.sensors_battery()
                plugged = True if b is None else bool(b.power_plugged)
            except Exception:  # noqa: BLE001
                pass
            ok1, m1 = self._set_cpu_max(profile.cpu_ac if plugged else profile.cpu_dc)
            ok2, m2 = self._set_profile(profile.overlay)
            return ok1 and ok2, f"{m1}; {m2}"
        except Exception as e:  # noqa: BLE001
            log.exception("apply failed")
            return False, f"{type(e).__name__}: {e}"

    def diagnostics(self) -> str:
        out = [tr("Активный overlay: {name}", name=self.current_overlay() and OVERLAY_NAMES.get(self.current_overlay()) or "?")]
        if self.ppctl:
            out.append(_run([self.ppctl, "list"]).stdout.strip())
        else:
            out.append("powerprofilesctl not found: sudo apt install power-profiles-daemon")
        ip = os.path.join(self.sysfs, "intel_pstate", "max_perf_pct")
        out.append(f"intel_pstate max_perf_pct: {linux.read_text(ip)}" if os.path.exists(ip) else "no intel_pstate")
        return "\n".join(out)


def create_backend(dry_run: bool = False) -> PowerBackend:
    if dry_run:
        return DryRunPower()
    if sys.platform == "win32":
        return WindowsPower()
    if sys.platform.startswith("linux"):
        return LinuxPower()
    return DryRunPower()

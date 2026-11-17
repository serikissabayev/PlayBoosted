"""Проверка Windows-специфичного кода на заглушках (на реальной Windows не запускаем здесь)."""
import ctypes
import subprocess
import sys
import types

import pytest

from gameboost import power as pw
from gameboost.power import (OVERLAY_EFFICIENCY, OVERLAY_PERFORMANCE, Profile, WindowsPower, _GUID)


def test_guid_roundtrip():
    for g in (OVERLAY_EFFICIENCY, OVERLAY_PERFORMANCE, "00000000-0000-0000-0000-000000000000"):
        assert _GUID.from_str(g).to_str() == g


class FakeFn:
    def __init__(self, rc=0, store=None, name=""):
        self.rc, self.store, self.name, self.restype = rc, store, name, None
        self.calls = []

    def __call__(self, arg):
        self.calls.append(arg)
        if hasattr(arg, "_obj"):          # byref(...): заполняем «текущий» GUID
            arg._obj.__init__()
            ctypes.memmove(ctypes.byref(arg._obj), __import__("uuid").UUID(self.store).bytes_le, 16)
        return self.rc


class FakeDll:
    def __init__(self, rc=0):
        self.PowerSetActiveOverlayScheme = FakeFn(rc)
        self.PowerGetActualOverlayScheme = FakeFn(0, store=OVERLAY_PERFORMANCE)


@pytest.fixture
def winpower(monkeypatch):
    dll = FakeDll()
    monkeypatch.setattr(ctypes, "WinDLL", lambda name: dll, raising=False)
    cmds = []

    def fake_run(args, timeout=20):
        cmds.append(args)
        return subprocess.CompletedProcess(args, 0, "", "")
    monkeypatch.setattr(pw, "_run", fake_run)
    return WindowsPower(), dll, cmds


def test_apply_sends_cpu_limits_then_overlay(winpower):
    wp, dll, cmds = winpower
    ok, msg = wp.apply(Profile("quiet", OVERLAY_EFFICIENCY, 30, 25))
    assert ok, msg
    assert ["powercfg", "/setacvalueindex", "SCHEME_CURRENT", "SUB_PROCESSOR", "PROCTHROTTLEMAX", "30"] in cmds
    assert ["powercfg", "/setdcvalueindex", "SCHEME_CURRENT", "SUB_PROCESSOR", "PROCTHROTTLEMAX", "25"] in cmds
    assert cmds[-1] == ["powercfg", "/setactive", "SCHEME_CURRENT"]
    g = dll.PowerSetActiveOverlayScheme.calls[0]
    assert isinstance(g, _GUID) and g.to_str() == OVERLAY_EFFICIENCY


def test_current_overlay_reads_guid(winpower):
    wp, dll, cmds = winpower
    assert wp.current_overlay() == OVERLAY_PERFORMANCE


def test_overlay_failure_falls_back_to_powercfg(monkeypatch):
    dll = FakeDll(rc=5)
    monkeypatch.setattr(ctypes, "WinDLL", lambda name: dll, raising=False)
    cmds = []
    monkeypatch.setattr(pw, "_run", lambda a, timeout=20: cmds.append(a) or subprocess.CompletedProcess(a, 0, "", ""))
    ok, msg = WindowsPower().apply(Profile("game", OVERLAY_PERFORMANCE, 100, 100))
    assert ok and ["powercfg", "/overlaysetactive", "OVERLAY_SCHEME_MAX"] in cmds


def test_powercfg_failure_reports_error(monkeypatch):
    monkeypatch.setattr(ctypes, "WinDLL", lambda name: FakeDll(), raising=False)
    monkeypatch.setattr(pw, "_run", lambda a, timeout=20: subprocess.CompletedProcess(a, 1, "", "Access denied"))
    ok, msg = WindowsPower().apply(Profile("quiet", OVERLAY_EFFICIENCY, 30, 30))
    assert not ok and "Access denied" in msg


# ---------------------------------------------------------------- GPU (PDH)
def make_fake_pdh(english=True):
    m = types.ModuleType("win32pdh")
    m.PERF_DETAIL_WIZARD = 400
    m.PDH_FMT_DOUBLE = 0x200
    inst = ["pid_100_luid_0x0_0x1_phys_0_eng_0_engtype_3D", "pid_100_luid_0x0_0x1_phys_0_eng_1_engtype_3D",
            "pid_200_luid_0x0_0x1_phys_0_eng_0_engtype_3D", "pid_200_luid_0x0_0x1_phys_0_eng_0_engtype_Copy"]
    m.values = {}
    m.added = []

    def enum_items(a, b, obj, lvl):
        if obj == "GPU Engine" and english:
            return [], inst
        if obj == "Графический процессор":
            return [], inst
        raise RuntimeError("no such object")
    m.EnumObjectItems = enum_items
    m.EnumObjects = lambda *a: ["Процессор", "Графический процессор"]
    m.OpenQuery = lambda: "q"
    m.AddEnglishCounter = lambda q, path: (m.added.append(path), path)[1]
    m.RemoveCounter = lambda h: None
    m.CollectQueryData = lambda q: None
    m.GetFormattedCounterValue = lambda h, fmt: (0, m.values.get(h, 0.0))
    return m, inst


@pytest.mark.parametrize("english", [True, False])
def test_pdh_monitor_sums_per_pid(monkeypatch, english):
    fake, inst = make_fake_pdh(english)
    monkeypatch.setitem(sys.modules, "win32pdh", fake)
    from gameboost.gpu import PdhGpuMonitor
    mon = PdhGpuMonitor()
    assert mon.available
    # только 3D-движки; Copy пропущен
    assert len(fake.added) == 3 and all("engtype_3D" in p for p in fake.added)
    for p in fake.added:
        fake.values[p] = 30.0 if "pid_100" in p else 80.0
    assert mon.sample() == {}                 # прогрев: первая выборка пустая
    out = mon.sample()
    assert out == {100: 60.0, 200: 80.0}


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="только Linux")
def test_gpu_factory_falls_back_to_null_on_linux():
    from gameboost.gpu import create_monitor, NullGpuMonitor
    assert isinstance(create_monitor(), NullGpuMonitor)


def test_no_powercfg_when_session_ending(monkeypatch):
    from gameboost import power
    calls = []
    monkeypatch.setattr(power.subprocess, "run", lambda *a, **k: calls.append(a))
    monkeypatch.setattr(power, "_ENDING", True)
    r = power._run(["powercfg", "/getactivescheme"])
    assert r.returncode != 0 and not calls

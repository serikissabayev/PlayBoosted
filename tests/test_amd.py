"""Radeon: Linux (amdgpu, файлы драйвера) и Windows (ADL OverdriveN) на подделках настоящего формата."""
from __future__ import annotations

import ctypes

import pytest

from gameboost import amd, fan as fanmod, gpuoc

POLARIS_OD = """OD_SCLK:
0:        300MHz        750mV
1:        600MHz        769mV
2:        900MHz        881mV
3:       1145MHz        968mV
4:       1215MHz       1018mV
5:       1257MHz       1062mV
6:       1300MHz       1093mV
7:       1366MHz       1150mV
OD_MCLK:
0:        300MHz        750mV
1:       2000MHz        950mV
OD_RANGE:
SCLK:     300MHz       2000MHz
MCLK:     300MHz       2250MHz
VDDC:     750mV        1200mV
"""

RDNA2_OD = """OD_SCLK:
0: 500Mhz
1: 2475Mhz
OD_MCLK:
0: 97Mhz
1: 1000MHz
OD_RANGE:
SCLK:     500Mhz       2800Mhz
MCLK:     674Mhz       1075Mhz
"""


class FakePolarisFile:
    """pp_od_clk_voltage как в ядре: «s N МГц мВ» меняет черновик, «c» применяет, «r» сбрасывает на заводские."""

    def __init__(self, path, text):
        self.path, self.default = path, amd.parse_od(text)
        self.table = [list(x) for x in self.default["sclk"]]
        self.draft = [list(x) for x in self.table]
        self.render()

    def render(self):
        lines = ["OD_SCLK:"] + [f"{i}:  {c}MHz  {v}mV" for i, c, v in self.table]
        lines += ["OD_RANGE:", "SCLK:     300MHz       2000MHz"]
        self.path.write_text("\n".join(lines) + "\n")

    def command(self, cmd):
        p = cmd.split()
        if p[0] == "s":
            self.draft[int(p[1])][1] = int(p[2])
        elif p[0] == "c":
            self.table = [list(x) for x in self.draft]
        elif p[0] == "r":
            self.draft = [list(x) for x in self.default["sclk"]]
        self.render()


def _card(tmp_path, od_text=POLARIS_OD, name="Radeon RX 580 Series", cap=145_000_000, default_cap=True):
    dev = tmp_path / "drm" / "card0" / "device"
    hw = dev / "hwmon" / "hwmon3"
    hw.mkdir(parents=True)
    (dev / "vendor").write_text("0x1002\n")
    (dev / "product_name").write_text(name + "\n")
    (dev / "power_dpm_force_performance_level").write_text("auto\n")
    (dev / "pp_od_clk_voltage").write_text(od_text or "")
    (hw / "temp1_input").write_text("64000\n")
    (hw / "power1_average").write_text("72000000\n")
    (hw / "power1_cap").write_text(f"{cap}\n")
    (hw / "power1_cap_min").write_text("0\n")
    if default_cap:
        (hw / "power1_cap_default").write_text(f"{cap}\n")
    return dev, hw


@pytest.fixture
def polaris(tmp_path, monkeypatch):
    dev, hw = _card(tmp_path)
    f = FakePolarisFile(dev / "pp_od_clk_voltage", POLARIS_OD)
    real = amd._write

    def write(path, text):
        if path.endswith("pp_od_clk_voltage"):
            f.command(text.strip())
            return True
        return real(path, text)
    monkeypatch.setattr(amd, "_write", write)
    monkeypatch.setattr(amd.os, "geteuid", lambda: 0, raising=False)
    card = amd.AmdSysfs(str(dev), state_file=str(tmp_path / "amd.json"))
    return card, f, dev, hw


def test_parse_polaris_and_rdna():
    od = amd.parse_od(POLARIS_OD)
    assert od["sclk"][-1] == (7, 1366, 1150) and od["range"] == (300, 2000) and len(od["sclk"]) == 8
    r = amd.parse_od(RDNA2_OD)
    assert r["sclk"] == [(0, 500, None), (1, 2475, None)] and r["range"] == (500, 2800)
    assert amd.parse_od("") is None and amd.parse_od("OD_MCLK:\n0: 100MHz") is None


def test_polaris_overclock_and_reset(polaris):
    card, f, dev, hw = polaris
    assert card.od_enabled() and card.name == "Radeon RX 580 Series" and card.temperature() == 64
    code, off = card.apply(5)
    assert code == "ok" and f.table[7][1] == round(1366 * 1.05) and off == round(1366 * 1.05) - 1366
    assert f.table[7][2] == 1150 and f.table[6][1] == 1300           # напряжение и другие ступени не трогаем
    assert (dev / "power_dpm_force_performance_level").read_text() == "manual"
    code, off = card.apply(10)                                        # всегда от заводской, а не от текущей
    assert f.table[7][1] == round(1366 * 1.10)
    assert card.reset() and f.table[7][1] == 1366
    assert (dev / "power_dpm_force_performance_level").read_text() == "auto"


def test_overclock_rejected_when_driver_ignores(polaris, monkeypatch):
    card, f, dev, hw = polaris
    monkeypatch.setattr(f, "command", lambda cmd: None)              # драйвер «принял», но ничего не поменял
    code, _ = card.apply(5)
    assert code == "failed"


def test_power_cap_for_light_games(polaris):
    card, f, dev, hw = polaris
    assert abs(card.power_ratio() - 72 / 145) < 0.01
    assert card.set_clock_cap(60) and int((hw / "power1_cap").read_text()) == 87_000_000
    assert card.set_clock_cap(0) and int((hw / "power1_cap").read_text()) == 145_000_000


def test_power_cap_restores_original_without_default_file(tmp_path, monkeypatch):
    dev, hw = _card(tmp_path, default_cap=False)
    card = amd.AmdSysfs(str(dev), state_file=str(tmp_path / "amd.json"))
    assert card.set_clock_cap(50) and int((hw / "power1_cap").read_text()) == 72_500_000
    assert card.set_clock_cap(0) and int((hw / "power1_cap").read_text()) == 145_000_000


def test_overdrive_disabled_is_locked_with_hint(tmp_path, monkeypatch):
    dev, hw = _card(tmp_path, od_text="")
    monkeypatch.setattr(amd, "amd_devices", lambda base="/sys/class/drm": [str(dev)])
    monkeypatch.setattr(gpuoc.sys, "platform", "linux")
    monkeypatch.setattr(gpuoc, "_load_nvml", lambda: (_ for _ in ()).throw(OSError("no nvidia")))
    monkeypatch.setattr(amd, "AMD_CONF", str(tmp_path / "none.conf"))
    oc = gpuoc.create_oc()
    assert not oc.available and oc.vendor == "AMD" and oc.hint == "amd_od" and oc.reason == "locked"
    (tmp_path / "none.conf").write_text("x")
    assert gpuoc.create_oc().hint == "amd_od_reboot"


def test_linux_radeon_goes_through_helper(tmp_path, monkeypatch):
    dev, hw = _card(tmp_path)
    monkeypatch.setattr(amd, "amd_devices", lambda base="/sys/class/drm": [str(dev)])
    monkeypatch.setattr(gpuoc.sys, "platform", "linux")
    monkeypatch.setattr(gpuoc.os, "geteuid", lambda: 1000, raising=False)
    monkeypatch.setattr(gpuoc, "_load_nvml", lambda: (_ for _ in ()).throw(OSError("no nvidia")))
    monkeypatch.setattr(gpuoc.atexit, "register", lambda f: None)
    from gameboost import roothelper
    monkeypatch.setattr(roothelper, "available", lambda: True)
    sent = []
    monkeypatch.setattr(roothelper, "oc", lambda pct: sent.append(pct) or ("ok", 68))
    oc = gpuoc.create_oc()
    assert isinstance(oc, gpuoc.HelperOC) and oc.vendor == "AMD" and oc.temperature() == 64
    assert oc.apply(5) == ("ok", 68) and sent == [5]
    monkeypatch.setattr(roothelper, "available", lambda: False)
    assert gpuoc.create_oc().reason == "admin"                        # без пакета .deb: нужны права


def test_helper_root_side_uses_radeon(polaris, monkeypatch):
    card, f, dev, hw = polaris
    from gameboost import roothelper
    monkeypatch.setattr(gpuoc, "_load_nvml", lambda: (_ for _ in ()).throw(OSError("no nvidia")))
    monkeypatch.setattr(amd, "linux_card", lambda: card)
    monkeypatch.setattr(roothelper.os, "geteuid", lambda: 0, raising=False)
    import io
    import contextlib
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        assert roothelper.main(["oc", "7"]) == 0
    assert out.getvalue().split()[0] == "ok" and f.table[7][1] == round(1366 * 1.07)
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        assert roothelper.main(["oc", "0"]) == 0
    assert out.getvalue().strip() == "ok 0" and f.table[7][1] == 1366
    with contextlib.redirect_stdout(io.StringIO()):
        assert roothelper.main(["clock", "60"]) == 0
    assert int((hw / "power1_cap").read_text()) == 87_000_000


def test_enable_overdrive(tmp_path):
    mask = tmp_path / "ppfeaturemask"
    mask.write_text("0xfff7bfff\n")
    conf = tmp_path / "modprobe.d" / "playboosted-amdgpu.conf"
    cmds = []
    assert amd.enable_overdrive(str(conf), str(mask), lambda c: cmds.append(c) or 0) == "reboot"
    assert conf.read_text() == "options amdgpu ppfeaturemask=0xfff7ffff\n" and cmds == [["update-initramfs", "-u"]]
    mask.write_text("0xffffffff\n")
    assert amd.enable_overdrive(str(conf), str(mask), lambda c: 1 / 0) == "ok"
    assert amd.overdrive_mask("0xfff7bfff") == "0xfff7ffff" and amd.overdrive_mask("garbage") is None


def test_fan_prefers_radeon_on_desktop(tmp_path):
    root = tmp_path / "hw"
    for i, chip in enumerate(("nct6775", "amdgpu")):
        d = root / f"hwmon{i}"
        d.mkdir(parents=True)
        (d / "name").write_text(chip + "\n")
        (d / "pwm1").write_text("100\n")
        (d / "pwm1_enable").write_text("2\n")
    b, _ = fanmod.detect(str(root), str(tmp_path / "nope"), nvml=False, state_file=str(tmp_path / "s.json"))
    assert b.name == "amdgpu" and len(b.channels) == 1                 # вентилятор процессора не трогаем


# =============================================================================== Windows: поддельный ADL
class FakeAdl:
    """Ведёт себя как atiadlxx.dll для одной RX 580 (OverdriveN): заводские и текущие ступени, лимит, кулер."""

    DEFAULT = [(30000, 750), (60000, 769), (90000, 881), (114500, 968), (121500, 1018), (125700, 1062),
               (130000, 1093), (136600, 1150)]

    def __init__(self, od_version=7, admin=True):
        self.od_version, self.admin = od_version, admin
        self.current = [list(x) for x in self.DEFAULT]
        self.tdp = 0
        self.fan_mode, self.fan_target = 1, 0

    def ADL2_Main_Control_Create(self, cb, enum, ctx):
        return 0

    def ADL2_Adapter_NumberOfAdapters_Get(self, ctx, n):
        n._obj.value = 2
        return 0

    def ADL2_Adapter_AdapterInfo_Get(self, ctx, infos, size):
        infos[0].iVendorID, infos[0].iAdapterIndex, infos[0].strAdapterName = 4318, 0, b"Intel UHD"
        infos[1].iVendorID, infos[1].iAdapterIndex, infos[1].strAdapterName = 1002, 3, b"Radeon RX 580 Series"
        return 0

    def ADL2_Adapter_Active_Get(self, ctx, idx, act):
        act._obj.value = 1
        return 0

    def ADL2_Overdrive_Caps(self, ctx, idx, sup, en, ver):
        assert idx == 3
        sup._obj.value, en._obj.value, ver._obj.value = 1, 1, self.od_version
        return 0

    def ADL2_OverdriveN_Capabilities_Get(self, ctx, idx, caps):
        c = caps._obj
        c.iMaximumNumberOfPerformanceLevels = 8
        c.sEngineClockRange.iMin, c.sEngineClockRange.iMax = 30000, 200000
        c.power.iMin, c.power.iMax, c.power.iDefault = -50, 50, 0
        c.fanSpeed.iMin, c.fanSpeed.iMax = 1000, 3300
        return 0

    def ADL2_OverdriveN_SystemClocks_Get(self, ctx, idx, lv):
        o = lv._obj
        src = self.DEFAULT if o.iMode == amd.ODN_DEFAULT else self.current
        for i, (clk, mv) in enumerate(src):
            o.aLevels[i].iClock, o.aLevels[i].iVddc, o.aLevels[i].iEnabled = clk, mv, 1
        return 0

    def ADL2_OverdriveN_SystemClocks_Set(self, ctx, idx, lv):
        if not self.admin:
            return amd.ADL_ERR_NO_ADMINISTRATOR
        o = lv._obj
        if o.iMode == amd.ODN_DEFAULT:
            self.current = [list(x) for x in self.DEFAULT]
        else:
            self.current = [[o.aLevels[i].iClock, o.aLevels[i].iVddc] for i in range(o.iNumberOfPerformanceLevels)]
        return 0

    def ADL2_OverdriveN_PowerLimit_Get(self, ctx, idx, p):
        p._obj.iTDPLimit = self.tdp
        return 0

    def ADL2_OverdriveN_PowerLimit_Set(self, ctx, idx, p):
        self.tdp = p._obj.iTDPLimit
        return 0

    def ADL2_OverdriveN_FanControl_Get(self, ctx, idx, f):
        f._obj.iCurrentFanSpeed = 1500 if self.fan_mode != amd.ODN_MANUAL else self.fan_target
        return 0

    def ADL2_OverdriveN_FanControl_Set(self, ctx, idx, f):
        self.fan_mode, self.fan_target = f._obj.iMode, f._obj.iTargetFanSpeed
        return 0

    def ADL2_OverdriveN_Temperature_Get(self, ctx, idx, kind, t):
        t._obj.value = 61000
        return 0

    def ADL2_Overdrive6_CurrentPower_Get(self, ctx, idx, kind, v):
        v._obj.value = 92 * 256
        return 0


def test_adl_polaris_overclock_power_fan():
    d = FakeAdl()
    a = amd.AdlOdn(d)
    assert a.odn and a.index == 3 and a.name == "Radeon RX 580 Series" and a.nlevels == 8
    assert a.temperature() == 61 and a.power_w() == 92 and abs(a.power_ratio() - 92 / 185) < 0.01
    assert a.max_clock_mhz() == 1366
    code, off = a.apply(5)
    assert code == "ok" and d.current[7][0] == round(136600 * 1.05) and off == (round(136600 * 1.05) - 136600) // 100
    assert d.current[6][0] == 130000 and d.current[7][1] == 1150
    assert a.current_offset() == off
    assert a.reset() and d.current == [list(x) for x in FakeAdl.DEFAULT] and a.current_offset() == 0
    assert a.set_clock_cap(60) and d.tdp == -40
    assert a.set_clock_cap(0) and d.tdp == 0
    assert a.fan_set(100) == "ok" and d.fan_mode == amd.ODN_MANUAL and d.fan_target == 3300
    assert a.fan_rpm() == [3300]
    assert a.fan_set(None) == "ok" and d.fan_mode == amd.ODN_DEFAULT
    assert "OverdriveN" in a.diagnostics()


def test_adl_needs_admin_and_rdna_unsupported():
    a = amd.AdlOdn(FakeAdl(admin=False))
    assert a.apply(5) == ("admin", 0)
    r = amd.AdlOdn(FakeAdl(od_version=8))
    assert not r.odn and r.apply(5) == ("unsupported", 0) and "версии 8" in r.diagnostics()


def test_windows_radeon_wiring(monkeypatch):
    a = amd.AdlOdn(FakeAdl())
    monkeypatch.setattr(amd, "adl", lambda: a)
    monkeypatch.setattr(gpuoc.sys, "platform", "win32")
    monkeypatch.setattr(gpuoc, "_load_nvml", lambda: (_ for _ in ()).throw(OSError("no nvidia")))
    monkeypatch.setattr(gpuoc.atexit, "register", lambda f: None)
    oc = gpuoc.create_oc()
    assert isinstance(oc, gpuoc.AmdOC) and oc.available and oc.vendor == "AMD" and oc.temperature() == 61
    assert oc.apply(3)[0] == "ok" and oc._dirty
    assert oc.reset() and not oc._dirty
    monkeypatch.setattr(fanmod.sys, "platform", "win32")
    b, _ = fanmod.detect(nvml=False)
    assert isinstance(b, fanmod.AmdAdlFan) and fanmod.FanControl(b).apply(fanmod.MAX) == "ok"
    assert fanmod.FanControl(b).apply(fanmod.AUTO) == "ok"


def test_board_power_table():
    assert amd.board_power("Radeon RX 580 Series") == 185 and amd.board_power("Radeon RX 7900 XTX") is None
    assert ctypes is not None

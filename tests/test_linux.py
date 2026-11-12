"""Linux-бэкенды: проверяются на моках и временных каталогах, поэтому идут на любой ОС."""
import os
import sys

import pytest

from gameboost import autostart, linux, power, scanner, sensors
from gameboost.power import OVERLAY_BALANCED, OVERLAY_EFFICIENCY, OVERLAY_PERFORMANCE, LinuxPower, Profile
from gameboost.ui.elevate import pkexec_command


def test_wine_cmdline_to_real_exe():
    assert linux.real_exe("/usr/lib/wine/wine64-preloader", ["Z:\\home\\u\\g\\Game.exe"]) == "/home/u/g/Game.exe"
    assert linux.real_exe("/home/u/x/proton/files/bin/wine64-preloader", ["C:\\Program Files\\a.exe"]) == "C:\\Program Files\\a.exe"
    assert linux.real_exe("/opt/game/bin", ["/opt/game/bin"]) == "/opt/game/bin"      # не wine: без изменений
    assert linux.real_exe("/usr/bin/wine64-preloader", None) == "/usr/bin/wine64-preloader"


def test_fdinfo_parse_and_sampler(tmp_path):
    txt = "pos:\t0\ndrm-driver:\tamdgpu\ndrm-client-id:\t7\ndrm-engine-gfx:\t1000000000 ns\n"
    assert linux.parse_fdinfo(txt) == ("7", 10 ** 9)
    assert linux.parse_fdinfo("pos: 0\n") is None
    d = tmp_path / "123" / "fdinfo"
    d.mkdir(parents=True)
    f = d / "5"
    s = linux.DrmFdinfoSampler(str(tmp_path))
    f.write_text(txt)
    assert s.sample(now=10.0) == {}
    f.write_text(txt.replace("1000000000", "1500000000"))
    out = s.sample(now=11.0)                       # 0.5 с работы за 1 с = 50 %
    assert out[123] == pytest.approx(50.0)


def test_amd_sysfs_reader(tmp_path):
    dev = tmp_path / "card0" / "device"
    (dev / "hwmon" / "hwmon3").mkdir(parents=True)
    (dev / "vendor").write_text("0x1002\n")
    (dev / "product_name").write_text("Radeon RX 7800 XT\n")
    (dev / "gpu_busy_percent").write_text("42\n")
    (dev / "pp_dpm_sclk").write_text("0: 500Mhz\n1: 1800Mhz *\n2: 2400Mhz\n")
    (dev / "mem_info_vram_used").write_text(str(1024 * 1024 * 1024))
    (dev / "mem_info_vram_total").write_text(str(16 * 1024 * 1024 * 1024))
    (dev / "hwmon" / "hwmon3" / "temp1_input").write_text("61000\n")
    (dev / "hwmon" / "hwmon3" / "power1_average").write_text("150000000\n")
    g = linux.read_amd_gpu(str(tmp_path))
    assert g["name"] == "Radeon RX 7800 XT" and g["temp"] == 61 and g["util"] == 42
    assert g["clock"] == 1800 and g["clock_max"] == 2400 and g["power"] == 150
    assert g["mem_used"] == 1024 and g["mem_total"] == 16384
    assert linux.read_amd_gpu(str(tmp_path / "none")) is None


def test_battery_watts(tmp_path):
    b = tmp_path / "BAT0"
    b.mkdir()
    (b / "status").write_text("Discharging\n")
    (b / "current_now").write_text("2000000\n")      # 2 А
    (b / "voltage_now").write_text("12000000\n")     # 12 В
    w, charging = linux.battery_watts(str(tmp_path))
    assert w == pytest.approx(24.0) and charging is False
    (b / "power_now").write_text("15000000\n")
    (b / "status").write_text("Charging\n")
    assert linux.battery_watts(str(tmp_path)) == (pytest.approx(15.0), True)


def test_rapl_meter(tmp_path):
    p = tmp_path / "intel-rapl:0"
    p.mkdir()
    (p / "energy_uj").write_text("1000000")
    m = linux.RaplMeter(str(tmp_path))
    assert m.watts(now=0.0) is None
    (p / "energy_uj").write_text("11000000")          # +10 Дж за 2 с
    assert m.watts(now=2.0) == pytest.approx(5.0)


def _fake_run(calls, rc=0, out="balanced\n"):
    class R:
        returncode, stdout, stderr = rc, out, ""

    def run(args, timeout=20):
        calls.append(list(args))
        return R()
    return run


def test_linux_power_profile_and_cpu_limit(tmp_path, monkeypatch):
    (tmp_path / "intel_pstate").mkdir()
    (tmp_path / "intel_pstate" / "max_perf_pct").write_text("100")
    calls = []
    monkeypatch.setattr(power, "_run", _fake_run(calls))
    p = LinuxPower(str(tmp_path))
    p.ppctl = "/usr/bin/powerprofilesctl"
    ok, msg = p.apply(Profile("g", OVERLAY_PERFORMANCE, 80, 60))
    assert ok, msg
    assert ["/usr/bin/powerprofilesctl", "set", "performance"] in calls
    assert (tmp_path / "intel_pstate" / "max_perf_pct").read_text() == "80" or \
           (tmp_path / "intel_pstate" / "max_perf_pct").read_text() == "60"      # зависит от того, есть ли батарея
    assert p.current_overlay() == OVERLAY_BALANCED
    p.apply(Profile("q", OVERLAY_EFFICIENCY, 30, 30))
    assert ["/usr/bin/powerprofilesctl", "set", "power-saver"] in calls


def test_linux_power_without_root_skips_limit(tmp_path, monkeypatch):
    cpu = tmp_path / "cpu0" / "cpufreq"
    cpu.mkdir(parents=True)
    (cpu / "cpuinfo_max_freq").write_text("4000000")
    (cpu / "scaling_max_freq").write_text("4000000")
    os.chmod(cpu / "scaling_max_freq", 0o444)
    monkeypatch.setattr(power, "_run", _fake_run([]))
    p = LinuxPower(str(tmp_path))
    p.ppctl = "/x/powerprofilesctl"
    ok, msg = p._set_cpu_max(50)
    assert ok                                         # без root лимит пропускается, это не ошибка
    if os.geteuid() != 0:
        assert "skipped" in msg


def test_autostart_desktop_file(tmp_path, monkeypatch):
    if not sys.platform.startswith("linux"):
        pytest.skip("linux only")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert not autostart.is_autostart()
    assert autostart.set_autostart(True)
    f = tmp_path / "autostart" / "playboosted.desktop"
    text = f.read_text()
    assert "Exec=" in text and "--minimized" in text and autostart.is_autostart()
    assert autostart.set_autostart(False) and not f.exists()


def test_pkexec_command_keeps_user_environment():
    env = {"DISPLAY": ":0", "XAUTHORITY": "/home/u/.Xauthority", "HOME": "/root"}
    cmd = pkexec_command(["/opt/pb/main.py", "--minimized"], env, False, "/usr/bin/python3", "/home/u")
    assert cmd[:2] == ["pkexec", "env"]
    assert "DISPLAY=:0" in cmd and "HOME=/home/u" in cmd and "XDG_CONFIG_HOME=/home/u/.config" in cmd
    assert cmd[-2:] == ["--minimized", "--elevated"] and "/usr/bin/python3" in cmd


def test_scanner_finds_native_and_proton_games(tmp_path, monkeypatch):
    if not sys.platform.startswith("linux"):
        pytest.skip("linux only")
    steam = tmp_path / "Steam"
    game = steam / "steamapps" / "common" / "NativeGame"
    game.mkdir(parents=True)
    exe = game / "nativegame.x86_64"
    exe.write_bytes(b"\x7fELF" + b"\0" * 400_000 + b"libvulkan.so.1\0")
    os.chmod(exe, 0o755)
    (game / "libfoo.so").write_bytes(b"\x7fELF" + b"\0" * 400_000)
    os.chmod(game / "libfoo.so", 0o755)
    (steam / "steamapps" / "appmanifest_1.acf").write_text('"AppState"\n{\n"name" "Native Game"\n"installdir" "NativeGame"\n}\n')
    games = scanner.scan_steam([str(steam)])
    assert len(games) == 1 and games[0].name == "Native Game"
    assert games[0].exes == [str(exe)] and games[0].api == "Vulkan"


def test_nvml_loader_uses_linux_library(monkeypatch):
    from gameboost import gpuoc
    tried = []
    import ctypes

    def fake(path):
        tried.append(path)
        raise OSError("no")
    monkeypatch.setattr(ctypes, "CDLL", fake)
    monkeypatch.setattr(sys, "platform", "linux")
    with pytest.raises(OSError):
        gpuoc._load_nvml()
    assert tried[0] == "libnvidia-ml.so.1"


def test_sensors_extra_linux_shape():
    d = sensors.read_extra_linux()
    assert set(d) == {"cpu_temp", "cpu_power", "bat_watts", "bat_charging"}


def test_shift_alt_chord_detector():
    from PySide6.QtCore import Qt
    from gameboost.ui.langswitch import ChordDetector
    S, A, X = Qt.Key.Key_Shift, Qt.Key.Key_Alt, Qt.Key.Key_A
    d = ChordDetector()
    d.press(S); d.press(A)
    assert d.release(A) is True            # сработало один раз
    assert d.release(S) is False
    d.press(S); d.press(A); d.press(X)     # между ними нажали другую клавишу: не язык
    assert d.release(A) is False and d.release(S) is False
    d.press(S)                              # только Shift
    assert d.release(S) is False
    d.press(A)                              # только Alt
    assert d.release(A) is False
    d.press(S); d.press(A)
    assert d.release(S) is True and d.release(A) is False    # порядок отпускания не важен


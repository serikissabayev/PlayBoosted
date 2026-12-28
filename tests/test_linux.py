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


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="только Linux")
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


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="только Linux")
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


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="только Linux")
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


# ------------------------------------------------------------------ помощник с правами root
class _FakeNvml:
    """Имитация драйвера: менять частоту можно только «от root» (allow=True)."""
    def __init__(self, allow, hi=200):
        self.allow, self.hi, self.cur, self.sets = allow, hi, 0, []

    def nvmlInit_v2(self): return 0
    def nvmlDeviceGetHandleByIndex_v2(self, i, h): return 0
    def nvmlDeviceGetName(self, h, buf, n): buf.value = b"Fake RTX"; return 0
    def nvmlDeviceGetMaxClockInfo(self, h, t, ref): ref._obj.value = 3000; return 0
    def nvmlDeviceGetTemperature(self, h, t, ref): ref._obj.value = 60; return 0

    def nvmlDeviceGetClockOffsets(self, h, ref):
        s = ref._obj
        s.clockOffsetMHz, s.minClockOffsetMHz, s.maxClockOffsetMHz = self.cur, -500, self.hi
        return 0

    def nvmlDeviceSetClockOffsets(self, h, ref):
        if not self.allow:
            return 4
        self.cur = ref._obj.clockOffsetMHz
        self.sets.append(self.cur)
        return 0


def _wire_helper(monkeypatch, tmp_path, drv_root, euid_user=1000):
    """pkexec подменён: «от root» выполняется roothelper.main с драйвером, которому разрешено менять частоту."""
    import io
    import contextlib
    from gameboost import gpuoc, roothelper
    helper, policy = tmp_path / "pb-helper", tmp_path / "p.policy"
    helper.write_text("x"); policy.write_text("x")
    monkeypatch.setattr(roothelper, "HELPER", str(helper))
    monkeypatch.setattr(roothelper, "POLICY", str(policy))
    monkeypatch.setattr(roothelper.shutil, "which", lambda n: "/usr/bin/pkexec")
    monkeypatch.setattr(roothelper.sys, "platform", "linux")
    state = {"euid": euid_user, "calls": []}
    monkeypatch.setattr(roothelper.os, "geteuid", lambda: state["euid"], raising=False)

    def fake_call(*args):
        state["calls"].append(args)
        state["euid"] = 0
        monkeypatch.setattr(gpuoc, "_load_nvml", lambda: drv_root)
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                rc = roothelper.main(list(args))
        finally:
            state["euid"] = euid_user
        lines = buf.getvalue().strip().splitlines()
        return rc, lines[-1] if lines else ""
    monkeypatch.setattr(roothelper, "call", fake_call)
    return state


def test_helper_oc_without_root_gui(monkeypatch, tmp_path):
    """Обычный пользователь: сам драйвер отказывает (нужен root), но через помощника разгон ставится и снимается."""
    from gameboost import gpuoc
    drv_user = _FakeNvml(allow=False)
    drv_root = _FakeNvml(allow=True)
    state = _wire_helper(monkeypatch, tmp_path, drv_root)
    assert gpuoc.NvmlOC(drv_user).apply(5)[0] == gpuoc.NO_ADMIN        # без помощника: «нужны права администратора»
    monkeypatch.setattr(gpuoc, "_load_nvml", lambda: drv_user)
    monkeypatch.setattr(gpuoc.sys, "platform", "linux")
    monkeypatch.setattr(gpuoc.atexit, "register", lambda f: None)
    oc = gpuoc.create_oc()
    assert isinstance(oc, gpuoc.HelperOC) and oc.vendor == "NVIDIA" and oc.name == "Fake RTX"
    assert oc.temperature() == 60
    code, off = oc.apply(5)
    assert (code, off) == (gpuoc.OK, 150) and drv_root.cur == 150 and oc.offset == 150
    drv_user.cur = drv_root.cur                                         # драйвер один на всех
    oc.reset()
    assert drv_root.cur == 0 and oc.offset == 0


def test_helper_rejects_bad_arguments(monkeypatch):
    from gameboost import roothelper
    monkeypatch.setattr(roothelper.os, "geteuid", lambda: 0, raising=False)
    for bad in (["oc", "50"], ["oc", "-5"], ["oc", "4"], ["oc"], ["rm", "1"], ["cpu-max", "0"], ["cpu-max", "101"],
                ["oc", "5", "x"], ["cpu-max", "9999"], []):
        assert roothelper.main(bad) == 2, bad
    monkeypatch.setattr(roothelper.os, "geteuid", lambda: 1000, raising=False)
    assert roothelper.main(["oc", "5"]) == 3                            # не root: помощник ничего не делает


def test_helper_denied_maps_to_admin(monkeypatch):
    from gameboost import roothelper
    monkeypatch.setattr(roothelper, "call", lambda *a: (126, ""))
    assert roothelper.oc(5) == ("admin", 0)
    monkeypatch.setattr(roothelper, "call", lambda *a: (0, "мусор"))
    assert roothelper.oc(5) == ("failed", 0)
    monkeypatch.setattr(roothelper, "call", lambda *a: (0, "ok 150"))
    assert roothelper.oc(5) == ("ok", 150)


def test_engine_oc_through_helper(monkeypatch, tmp_path):
    """Весь путь: режим «Игра» + уровень разгона -> помощник ставит частоту; выход из режима -> снимает."""
    from gameboost import gpuoc
    from gameboost.config import Store
    from gameboost.engine import Engine
    from gameboost.power import DryRunPower
    drv_user, drv_root = _FakeNvml(allow=False), _FakeNvml(allow=True)
    _wire_helper(monkeypatch, tmp_path, drv_root)
    monkeypatch.setattr(gpuoc, "_load_nvml", lambda: drv_user)
    monkeypatch.setattr(gpuoc.sys, "platform", "linux")
    monkeypatch.setattr(gpuoc.atexit, "register", lambda f: None)
    store = Store(tmp_path / "cfg")
    store.settings.mode = "max"
    from gameboost.gpu import FakeGpuMonitor
    eng = Engine(store, DryRunPower(), FakeGpuMonitor(), lister=lambda: [], oc=gpuoc.create_oc(),
                 state_file=tmp_path / "st.json")
    eng.set_oc_level(2)
    eng.tick()
    snap = eng.snapshot()
    assert snap["oc"]["error"] == "" and snap["oc"]["applied"] == 2 and drv_root.cur == 150
    drv_user.cur = drv_root.cur
    eng.set_mode("saver")
    eng.tick()
    assert drv_root.cur == 0 and eng.snapshot()["oc"]["applied"] == 0


def test_linux_cpu_limit_through_helper(monkeypatch, tmp_path):
    from gameboost import roothelper
    from gameboost.power import LinuxPower
    p = LinuxPower(sysfs=str(tmp_path))
    monkeypatch.setattr(p, "_cpu_direct", lambda pct: (True, "cpu limit skipped (Permission denied)"))
    calls = []
    monkeypatch.setattr(roothelper, "available", lambda: True)
    monkeypatch.setattr(roothelper, "cpu_max", lambda pct: calls.append(pct) or True)
    assert p._set_cpu_max(30) == (True, "cpu max 30% (helper)")
    assert p._set_cpu_max(30)[0] and calls == [30]                      # то же значение второй раз не отправляем
    assert p._set_cpu_max(100)[0] and calls == [30, 100]


# ------------------------------------------------------------------ сброс разгона обязан быть подтверждён
class _FlakyOC:
    """Разгон ставится, а сброс первые N раз не срабатывает (отказ polkit, сбой драйвера)."""
    available, vendor, name = True, "NVIDIA", "Flaky"

    def __init__(self, fail_resets):
        self.cur, self.fail, self.resets = 0, fail_resets, 0

    def apply(self, pct):
        self.cur = 150
        return "ok", 150

    def reset(self):
        self.resets += 1
        if self.fail > 0:
            self.fail -= 1
            return False
        self.cur = 0
        return True

    def current_offset(self):
        return self.cur

    def temperature(self):
        return 60


def _engine_with(oc, tmp_path, mode="max"):
    from gameboost.config import Store
    from gameboost.engine import Engine
    from gameboost.gpu import FakeGpuMonitor
    from gameboost.power import DryRunPower
    store = Store(tmp_path / "cfg")
    store.settings.mode = mode
    return Engine(store, DryRunPower(), FakeGpuMonitor(), lister=lambda: [], oc=oc, state_file=tmp_path / "st.json")


def test_knob_off_retries_until_overclock_really_removed(tmp_path):
    """Крутилку выключили, а сброс не прошёл: программа НЕ пишет «выкл», показывает тревогу и повторяет до успеха."""
    oc = _FlakyOC(fail_resets=0)
    eng = _engine_with(oc, tmp_path)
    eng.tick()
    eng.set_oc_level(3)
    assert oc.cur == 150 and eng.snapshot()["oc"]["applied"] == 3
    oc.fail = 2
    eng.set_oc_level(0)                                   # крутилка в OFF, сброс №1 не сработал
    snap = eng.snapshot()["oc"]
    assert oc.cur == 150 and snap["error"] == "stuck" and snap["applied"] == 3
    eng.tick()                                            # сброс №2 не сработал
    assert oc.cur == 150 and eng.snapshot()["oc"]["error"] == "stuck"
    eng.tick()                                            # сброс №3 прошёл
    snap = eng.snapshot()["oc"]
    assert oc.cur == 0 and snap["error"] == "" and snap["applied"] == 0 and snap["actual"] == 0
    n = oc.resets
    eng.tick()
    assert oc.resets == n                                 # дальше зря не дёргаем


def test_foreign_offset_is_left_alone(tmp_path):
    """Смещение поставила другая программа (MSI Afterburner): не снимаем, не паникуем, один раз пишем в журнал."""
    oc = _FlakyOC(fail_resets=0)
    oc.cur = 300
    eng = _engine_with(oc, tmp_path, mode="saver")
    eng.tick(); eng.tick()
    snap = eng.snapshot()["oc"]
    assert oc.cur == 300 and oc.resets == 0 and snap["error"] == "" and snap["actual"] == 300
    eng.shutdown()
    assert oc.cur == 300 and oc.resets == 0               # и при выходе чужое не трогаем


def test_own_overclock_removed_after_crash(tmp_path):
    """Программу убили с включённым разгоном: метка на диске осталась, при следующем запуске снимаем (с повторами)."""
    oc = _FlakyOC(fail_resets=0)
    eng = _engine_with(oc, tmp_path)
    eng.tick()
    eng.set_oc_level(2)
    assert oc.cur == 150 and eng.store.settings.oc_dirty is True
    del eng                                               # «падение»: без shutdown
    oc.fail = 1
    eng2 = _engine_with(oc, tmp_path, mode="saver")
    eng2.tick()
    assert oc.cur == 150 and eng2.snapshot()["oc"]["error"] == "stuck"
    eng2.tick()
    assert oc.cur == 0 and eng2.store.settings.oc_dirty is False and eng2.snapshot()["oc"]["error"] == ""


def test_leaving_game_mode_removes_overclock_verified(tmp_path):
    oc = _FlakyOC(fail_resets=0)
    eng = _engine_with(oc, tmp_path)
    eng.tick()
    eng.set_oc_level(2)
    assert oc.cur == 150
    oc.fail = 1
    eng.set_mode("saver")
    eng.tick()
    eng.tick()
    assert oc.cur == 0 and eng.snapshot()["oc"]["applied"] == 0


def test_nvml_reset_zeroes_both_driver_calls_and_verifies():
    """Сброс идёт через оба вызова драйвера и проверяется чтением; непрошедший сброс возвращает False."""
    from gameboost import gpuoc

    class Drv(_FakeNvml):
        def __init__(self, allow, sticky=False):
            super().__init__(allow)
            self.old_calls, self.sticky = [], sticky

        def nvmlDeviceSetGpcClkVfOffset(self, h, v):
            if not self.allow:
                return 4
            self.old_calls.append(v.value)
            return 0

        def nvmlDeviceSetClockOffsets(self, h, ref):
            if self.sticky and ref._obj.clockOffsetMHz == 0:
                return 0                                  # драйвер ответил «успех», но частоту не вернул
            return super().nvmlDeviceSetClockOffsets(h, ref)

    d = Drv(allow=True)
    oc = gpuoc.NvmlOC(d)
    assert oc.apply(5) == ("ok", 150) and d.cur == 150
    assert oc.reset() is True and d.cur == 0 and d.old_calls == [0]
    d = Drv(allow=True, sticky=True)
    oc = gpuoc.NvmlOC(d)
    oc.apply(5)
    assert oc.reset() is False and d.cur == 150           # не подтверждено: честно сообщаем
    d = Drv(allow=False)
    assert gpuoc.NvmlOC(d).reset() is True                # ничего не ставили и стоит ноль: всё в порядке
    d.cur = 150
    assert gpuoc.NvmlOC(d).reset() is False               # стоит чужое смещение, а прав снять нет


def test_helper_reset_does_not_trust_zero_reading(monkeypatch, tmp_path):
    """Первый сброс в сессии всегда идёт через помощника, даже если драйвер при чтении отвечает «0»."""
    from gameboost import gpuoc
    drv_user, drv_root = _FakeNvml(allow=False), _FakeNvml(allow=True)
    state = _wire_helper(monkeypatch, tmp_path, drv_root)
    oc = gpuoc.HelperOC(gpuoc.NvmlOC(drv_user))
    drv_root.cur = 150                                    # реально разогнано, а обычному пользователю драйвер врёт «0»
    assert oc.reset() is True and drv_root.cur == 0 and state["calls"] == [("oc", "0")]
    oc.apply(5)
    assert drv_root.cur == 150
    assert oc.reset() is True and drv_root.cur == 0       # после своего разгона сбрасываем всегда, чтение не спрашиваем


# ------------------------------------------------------------------ окружение для системных команд и автоперезапуск
def test_restore_child_env_for_frozen_linux():
    """Собранная программа не должна отдавать свои библиотеки systemctl, powerprofilesctl и другим командам."""
    import main
    env = {"LD_LIBRARY_PATH": "/opt/playboosted/lib", "LD_LIBRARY_PATH_ORIG": "/usr/local/lib", "PATH": "/usr/bin"}
    main.restore_child_env(env, frozen=True, platform="linux")
    assert env == {"LD_LIBRARY_PATH": "/usr/local/lib", "PATH": "/usr/bin"}
    env = {"LD_LIBRARY_PATH": "/opt/playboosted/lib"}
    main.restore_child_env(env, frozen=True, platform="linux")
    assert env == {}                                    # до запуска переменной не было: убираем совсем
    env = {"LD_LIBRARY_PATH": "/x"}
    main.restore_child_env(env, frozen=False, platform="linux")
    main.restore_child_env(env, frozen=True, platform="win32")
    assert env == {"LD_LIBRARY_PATH": "/x"}             # из исходников и на Windows не трогаем


def test_watchdog_systemd_units(monkeypatch, tmp_path):
    from gameboost import autostart
    monkeypatch.setattr(autostart.sys, "platform", "linux")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.setattr(autostart, "_exec_line", lambda: "/usr/bin/playboosted --minimized")
    calls = []

    class R:
        returncode, stderr, stdout = 0, "", ""
    monkeypatch.setattr(autostart.subprocess, "run", lambda a, **k: calls.append(a) or R())
    assert autostart.set_watchdog(True) is True
    svc = (tmp_path / "systemd" / "user" / "playboosted-watchdog.service").read_text()
    assert "Type=exec" in svc and "ExecStart=/usr/bin/playboosted --minimized" in svc
    assert calls[0][:3] == ["systemctl", "--user", "import-environment"] and "DISPLAY" in calls[0]
    assert ["systemctl", "--user", "enable", "--now", "playboosted-watchdog.timer"] in calls
    fails = []

    class Bad:
        returncode, stderr, stdout = 1, "Failed to connect to bus", ""
    monkeypatch.setattr(autostart.subprocess, "run", lambda a, **k: fails.append(a) or (Bad() if "enable" in a else R()))
    assert autostart.set_watchdog(True) is False
    assert autostart.set_watchdog(False) is True
    assert not (tmp_path / "systemd" / "user" / "playboosted-watchdog.service").exists()


def test_launch_command_uses_deb_launcher(monkeypatch):
    from gameboost import autostart
    monkeypatch.setattr(autostart.sys, "frozen", True, raising=False)
    monkeypatch.setattr(autostart.sys, "platform", "linux")
    monkeypatch.setattr(autostart.os.path, "exists", lambda p: p == autostart.LINUX_LAUNCHER)
    assert autostart.launch_command() == ["/usr/bin/playboosted", "--minimized"]


def test_max_falls_back_to_balanced_without_performance_profile(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from gameboost import power
    p = power.LinuxPower(str(tmp_path))
    p.ppctl = "ppctl"
    listing = ["* balanced:\n  power-saver:\n"]
    sets = []

    def run(cmd):
        if cmd[1] == "list":
            return SimpleNamespace(returncode=0, stdout=listing[0], stderr="")
        sets.append(cmd[2])
        return SimpleNamespace(returncode=int(cmd[2] == "performance"), stdout="", stderr="no")
    monkeypatch.setattr(power, "_run", run)
    assert p._set_profile(power.OVERLAY_PERFORMANCE)[0] and sets == ["performance", "balanced"] and p.no_performance
    listing[0] = "  performance:\n* balanced:\n"           # режим есть, просто не включился: это ошибка, повторим
    assert not p._set_profile(power.OVERLAY_PERFORMANCE)[0]

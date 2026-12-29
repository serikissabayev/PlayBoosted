"""Исправления 1.2.0: чистое окружение, блокировка, битые настройки, прежнее питание, слетевший разгон, FPS."""
import json
import os
import subprocess
import sys

import pytest

from gameboost import config, safeenv
from gameboost.config import Store
from gameboost.engine import Engine
from gameboost.gpu import FakeGpuMonitor
from gameboost.power import OVERLAY_BALANCED, OVERLAY_PERFORMANCE, DryRunPower


# ------------------------------------------------------------ окружение
def test_clean_env_drops_everything_that_loads_code():
    own = os.path.abspath("/opt/app/lib")
    env = {"QT_QPA_PLATFORM_PLUGIN_PATH": "/evil", "QT_PLUGIN_PATH": os.path.join(own, "PySide6", "plugins"),
           "QML2_IMPORT_PATH": "/evil", "OPENSSL_CONF": "/evil/o.cnf", "COR_PROFILER_PATH": "x", "PSModulePath": "x",
           "QT_SCALE_FACTOR": "1.5", "HOME": "/home/u", "QT_OPENGL_DLL": "evil"}
    gone = safeenv.clean(env, frozen=True, platform="linux", own_dir=own)
    assert set(env) == {"QT_PLUGIN_PATH", "QT_SCALE_FACTOR", "HOME"} and "COR_PROFILER_PATH" in gone
    env = {"QT_PLUGIN_PATH": os.path.join(own, "p") + os.pathsep + "/evil"}
    safeenv.clean(env, frozen=True, platform="linux", own_dir=own)
    assert not env                                       # своя папка вперемешку с чужой тоже не годится
    env = {"QT_PLUGIN_PATH": "/dev"}
    assert safeenv.clean(env, frozen=False) == [] and env     # из исходников ничего не трогаем


@pytest.mark.skipif(sys.platform != "win32", reason="настоящая Windows")
def test_system_programs_by_full_path(monkeypatch, tmp_path):
    from gameboost import sensors
    fake = tmp_path / "nvidia-smi.exe"
    fake.write_bytes(b"x")
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("SystemRoot", str(tmp_path))
    assert sensors.find_nvidia_smi() != str(fake)
    for n in ("schtasks", "powercfg", "powershell"):
        p = safeenv.sysexe(n)
        assert os.path.isfile(p) and str(tmp_path) not in p


@pytest.mark.skipif(sys.platform != "win32", reason="настоящая Windows")
def test_windows_reads_cpu_limits():
    from gameboost.power import WindowsPower
    lim = WindowsPower().cpu_limits()
    assert lim is not None and all(5 <= x <= 100 for x in lim)


def test_schtasks_answer_in_console_encoding(monkeypatch):
    """Русская Windows: «ОШИБКА» в cp866 не разбирается как cp1251 и раньше роняла включение автоперезапуска."""
    from gameboost import wintasks
    real = subprocess.run
    raw = "ОШИБКА: Не удается найти файл".encode("cp866")

    def run(cmd, **k):
        k.pop("creationflags", None)
        return real([sys.executable, "-c", f"import sys;sys.stderr.buffer.write({raw!r});sys.exit(1)"], encoding="cp1251", **k)
    monkeypatch.setattr(wintasks.subprocess, "run", run)
    assert wintasks.schtasks("/Delete", "/TN", "x", "/F").returncode == 1


# ------------------------------------------------------------ блокировка
@pytest.mark.parametrize("content", [b"", b"\0" * 40, b"999999999\nPlayBoosted\nOLDNAME\n", b"999999999\nPlayBoosted\n"])
def test_lock_left_after_power_loss(tmp_path, content):
    import main
    p = tmp_path / "l.lock"
    p.write_bytes(content)
    lock, got = main.take_lock(p, wait=0.2)
    assert got
    lock.unlock()


def test_lock_of_running_copy_is_respected(tmp_path):
    import main
    p = tmp_path / "l.lock"
    first, got = main.take_lock(p)
    assert got
    second, got2 = main.take_lock(p, wait=0.2)
    assert not got2 and p.exists()
    first.unlock()


# ------------------------------------------------------------ битые настройки
def _store(tmp_path, **files):
    for k, v in files.items():
        (tmp_path / f"{k}.json").write_text(json.dumps(v), encoding="utf-8")
    return Store(tmp_path)


def test_wrong_values_fall_back(tmp_path):
    st = _store(tmp_path, settings={"oc_level": "abc", "poll_interval": "x", "cpu_ac": None, "cpu_dc": 900, "smart": "да",
                                    "theme": 5, "language": "fr", "gpu_threshold": float("nan"), "currency": "₸",
                                    "poll_interval_x": 1, "mode": "max"},
                hidden=[[1], "a"], exclusions=[1, "A.EXE"],
                games=[{"id": "a", "name": "x", "exes": None}, {"id": "b", "name": "y", "exes": [5, "C:\\g.exe"]},
                       {"name": "без id"}, 7])
    s, d = st.settings, config.Settings()
    assert (s.oc_level, s.poll_interval, s.cpu_ac, s.smart, s.theme, s.language, s.gpu_threshold) == \
        (d.oc_level, d.poll_interval, d.cpu_ac, d.smart, d.theme, d.language, d.gpu_threshold)
    assert s.cpu_dc == 100 and s.currency == "₸" and s.mode == "max"
    assert st.hidden == {"a"} and "a.exe" in st.exclusions
    assert st.games["b"].exes == ["C:\\g.exe"] and st.games["a"].exes == []


def test_good_settings_survive_reload(tmp_path):
    st = Store(tmp_path)
    st.settings.poll_interval, st.settings.tariff, st.settings.mouse_left_ms = 3, 25, 80
    st.save()
    s = Store(tmp_path).settings
    assert (s.poll_interval, s.tariff, s.mouse_left_ms) == (3.0, 25.0, 80)


# ------------------------------------------------------------ прежнее питание
class Sys(DryRunPower):
    def __init__(self, overlay=OVERLAY_PERFORMANCE, cpu=(99, 80)):
        super().__init__()
        self.ov, self.cpu = overlay, cpu

    def apply(self, p):
        self.ov, self.cpu = p.overlay, (p.cpu_ac, p.cpu_dc)
        return super().apply(p)

    def current_overlay(self):
        return self.ov

    def cpu_limits(self):
        return self.cpu


def _engine(tmp_path, power, **k):
    st = Store(tmp_path)
    return Engine(st, power, FakeGpuMonitor(), lister=lambda: [], state_file=tmp_path / "state.json", **k)


def test_exit_restores_what_was_before(tmp_path):
    p = Sys()
    e = _engine(tmp_path, p)
    e.start()
    e.tick()
    assert p.ov == OVERLAY_BALANCED and p.cpu == (100, 100)
    e.shutdown()
    assert p.ov == OVERLAY_PERFORMANCE and p.cpu == (99, 80)
    assert Store(tmp_path).settings.orig_saved is False


def test_original_power_survives_a_crash(tmp_path):
    p = Sys()
    e = _engine(tmp_path, p)
    e.start()
    e.tick()                                             # «упала»: shutdown не было
    e = _engine(tmp_path, p)
    e.start()
    e.tick()
    e.shutdown()
    assert p.ov == OVERLAY_PERFORMANCE and p.cpu == (99, 80)


def test_cleanup_restores_only_leftovers(tmp_path):
    from gameboost import cleanup

    class Auto:
        set_autostart = set_watchdog = staticmethod(lambda on: True)

    class OC:
        reset = staticmethod(lambda: True)
    p = Sys()
    e = _engine(tmp_path, p)
    e.start()
    e.tick()
    from gameboost.fan import FanControl
    cleanup.run(power=p, oc=OC(), autostart=Auto(), fan=FanControl(None), store=Store(tmp_path))
    assert p.ov == OVERLAY_PERFORMANCE and p.cpu == (99, 80)
    n = len(p.history)
    cleanup.run(power=p, oc=OC(), autostart=Auto(), fan=FanControl(None), store=Store(tmp_path))
    assert len(p.history) == n


# ------------------------------------------------------------ драйвер сам снял разгон
class Card:
    available, vendor, name = True, "NVIDIA", "x"

    def __init__(self, blind=False):
        self.o, self.calls, self.blind = 0, 0, blind

    def apply(self, pct):
        self.o, self.calls = 100, self.calls + 1
        return "ok", 100

    def reset(self):
        self.o = 0
        return True

    def current_offset(self):
        return 0 if self.blind else self.o

    def temperature(self):
        return 50


def _oc_engine(tmp_path, card):
    clk = [0.0]
    e = _engine(tmp_path, Sys(), oc=card, clock=lambda: clk[0])
    e.store.settings.mode, e.oc_level = "max", 1
    e.start()

    def go(n=2):
        for _ in range(n):
            clk[0] += 2
            e.tick()
    go(3)
    return e, clk, go


def test_dropped_overclock_comes_back_once(tmp_path):
    card = Card()
    e, clk, go = _oc_engine(tmp_path, card)
    assert e.oc_applied == 1 and card.calls == 1
    card.o = 0
    go()
    assert card.o == 100 and card.calls == 2 and e.oc_applied == 1
    card.o = 0
    go(30)                                               # снова слетел: не воюем и честно показываем «выкл»
    assert card.calls == 2 and e.oc_applied == 0 and e.oc_error == "dropped" and e.snapshot()["oc"]["offset"] == 0
    e.set_mode("max")
    e.set_oc_level(1)
    assert e.oc_applied == 1 and e.oc_error == ""


def test_driver_that_never_reports_offset_is_not_a_drop(tmp_path):
    card = Card(blind=True)
    e, clk, go = _oc_engine(tmp_path, card)
    go(20)
    assert card.calls == 1 and e.oc_applied == 1


# ------------------------------------------------------------ FPS
def test_fps_reads_in_background_and_survives_denied(monkeypatch, tmp_path):
    import time

    from gameboost import fps
    ok = tmp_path / "ok.py"
    ok.write_text("import time\nprint('Application,ProcessID,MsBetweenPresents',flush=True)\n"
                  "for _ in range(400):\n print('g.exe,1,10.0',flush=True); time.sleep(.01)\n")
    real = subprocess.Popen

    def run(script):
        return lambda cmd, **k: real([sys.executable, str(script)], **{**k, "creationflags": 0})
    m = fps.FpsMeter()
    m.exe = "PresentMon"
    monkeypatch.setattr(fps.subprocess, "Popen", run(ok))
    t = time.monotonic()
    m.start(1)
    assert time.monotonic() - t < 0.3
    end = time.monotonic() + 8
    while m.current() is None and time.monotonic() < end:
        time.sleep(0.05)
    assert m.current() == pytest.approx(100.0)
    m.stop()
    assert m.current() is None
    bad = tmp_path / "bad.py"
    bad.write_text("import sys; print('error: access denied'); sys.exit(6)")
    monkeypatch.setattr(fps.subprocess, "Popen", run(bad))
    m.start(2)
    time.sleep(0.5)
    assert m.current() is None
    m.stop()


# ------------------------------------------------------------ Linux
@pytest.mark.skipif(not hasattr(os, "geteuid") or os.geteuid() != 0, reason="нужен root")
def test_give_back_does_not_follow_links(monkeypatch, tmp_path):
    import main
    d, victim = tmp_path / "d", tmp_path / "victim"
    d.mkdir()
    victim.write_text("x")
    (d / "link").symlink_to(victim)
    (d / "own.json").write_text("{}")
    os.chown(d, 1234, 1234)
    monkeypatch.setattr(main, "data_dir", lambda: d)
    main._give_back_files()
    assert victim.stat().st_uid == 0 and (d / "own.json").stat().st_uid == 1234


def test_boot_options_need_the_password_helper(monkeypatch):
    from gameboost import roothelper
    monkeypatch.setattr(roothelper.os, "geteuid", lambda: 0, raising=False)
    for cmd in roothelper.SETUP_CMDS:
        assert roothelper.main([cmd, "1"]) == 2
    assert roothelper.main(["oc", "0"], setup=True) == 2
    sent = []
    monkeypatch.setattr(roothelper.subprocess, "run",
                        lambda a, **k: sent.append(a) or subprocess.CompletedProcess(a, 0, "ok", ""))
    roothelper.fan_enable()
    roothelper.amd_overdrive_enable()
    roothelper.fan(1)
    assert [a[1] for a in sent] == [roothelper.SETUP, roothelper.SETUP, roothelper.HELPER]

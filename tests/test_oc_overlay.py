"""Разгон GPU, крутилка, оверлей и FPS (без железа: подставные бэкенды)."""
import sys

import pytest

from gameboost import fps, gpuoc
from gameboost.config import Store
from gameboost.engine import Engine
from gameboost.ui.overlay import format_lines


class FakeOC:
    available, vendor, name = True, "NVIDIA", "Fake GPU"

    def __init__(self, code="ok"):
        self.code, self.calls, self.offset = code, [], 0

    def apply(self, pct):
        self.calls.append(pct)
        if self.code == "ok":
            self.offset = int(pct * 20)
            return "ok", self.offset
        return self.code, 0

    def reset(self):
        self.calls.append("reset")
        self.offset = 0


def make_engine(tmp_path, oc):
    from gameboost.gpu import FakeGpuMonitor
    from gameboost.power import DryRunPower
    store = Store(tmp_path / "cfg")
    eng = Engine(store, DryRunPower(), FakeGpuMonitor(), lister=lambda: [], clock=lambda: 1000.0,
                 state_file=tmp_path / "state.json", oc=oc)
    eng.start()
    return eng


def test_percent_to_offset():
    assert gpuoc.percent_to_offset(2100, 3) == 60          # 63 -> кратно 15
    assert gpuoc.percent_to_offset(2100, 10) == 210
    assert gpuoc.percent_to_offset(2100, 10, limit=100) == 90
    assert gpuoc.percent_to_offset(0, 5) == 0 and gpuoc.percent_to_offset(2100, 0) == 0


def test_knob_level_at():
    from PySide6.QtCore import QPointF
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from gameboost.ui.knob import ANGLES, OcKnob
    k = OcKnob()
    c = k._center()
    for lvl, ang in enumerate(ANGLES):
        assert k.level_at(k._pt(c, 37, ang)) == lvl
    k.set_level(2)
    assert app is not None


def test_fps_parse():
    cols = fps.parse_header("Application,ProcessID,MsBetweenPresents,FrameTime")
    assert fps.frame_ms(cols, "Game.exe,10,16.7,16.7") == 16.7
    assert fps.frame_ms(cols, "Game.exe,10,abc,0") is None
    assert round(fps.fps_from_times([10.0] * 100)) == 100 and fps.fps_from_times([]) is None


def test_overlay_lines():
    data = {"gpu": {"clock": 1900, "mem_clock": 8000, "temp": 71}, "cpu_temp": 64}
    lines = format_lines({"applied": 2, "offset": 105}, data, 143.4, True)
    text = "\n".join(lines)
    assert "143" in text and "1900" in text and "8000" in text and "71" in text and "64" in text and "+105" in text
    assert "—" in format_lines({}, {}, None, True)[0]


def test_oc_only_in_game_mode_and_reset(tmp_path):
    oc = FakeOC()
    eng = make_engine(tmp_path, oc)
    assert oc.calls == []                              # при старте чужую частоту не трогаем (своей метки нет)
    eng.set_oc_level(2)                                 # сбалансированный: разгона нет
    assert eng.snapshot()["oc"]["applied"] == 0 and oc.calls == []
    eng.set_mode("max")
    assert eng.snapshot()["oc"]["applied"] == 2 and oc.calls[-1] == 5
    eng.set_mode("saver")                               # вышли из максимального -> снят, ручка на OFF
    o = eng.snapshot()["oc"]
    assert o["applied"] == 0 and o["level"] == 0 and oc.calls[-1] == "reset"
    assert eng.store.settings.oc_level == 0
    eng.set_mode("max")                                # обратно в максимальный: разгон сам не возвращается
    assert eng.snapshot()["oc"]["applied"] == 0
    eng.set_oc_level(2)
    assert eng.snapshot()["oc"]["applied"] == 2
    eng.shutdown()                                      # закрытие программы снимает всегда
    assert oc.calls[-1] == "reset" and oc.offset == 0


def test_oc_critical_not_saved_and_admin_error(tmp_path):
    oc = FakeOC()
    eng = make_engine(tmp_path, oc)
    eng.set_mode("max")
    eng.set_oc_level(4)
    assert eng.snapshot()["oc"]["applied"] == 4 and oc.calls[-1] == 10
    assert eng.store.settings.oc_level == 3            # Critical на следующий запуск не переносится
    bad = make_engine(tmp_path / "b", FakeOC("admin"))
    bad.set_mode("max")
    bad.set_oc_level(1)
    o = bad.snapshot()["oc"]
    assert o["applied"] == 0 and o["error"] == "admin"


def test_nvml_clock_offset_struct_version():
    import ctypes
    s = gpuoc._new_offset()
    assert ctypes.sizeof(s) == 24 and s.version == 24 | (1 << 24) and s.type == 0 and s.pstate == 0


def test_locked_range_reports_locked():
    class Lib:                       # драйвер говорит: диапазон 0..0
        def nvmlInit_v2(self): return 0
    oc = gpuoc.NvmlOC.__new__(gpuoc.NvmlOC)
    oc.max_clock, oc.handle, oc.offset = 2100, 1, 0
    oc.offset_range = lambda: (0, 0)
    assert oc.apply(5) == (gpuoc.LOCKED, 0)


def test_overlay_bar_metrics():
    from gameboost.ui.overlay import bar_metrics
    assert bar_metrics(1920, 1080)[0] == 14 and bar_metrics(2560, 1440)[0] == 18 and bar_metrics(3840, 2160)[0] == 27
    assert bar_metrics(800, 600)[0] == 11


def test_knob_turn_switches_to_game_without_dialogs(tmp_path, monkeypatch):
    """Ручка разгона активна в любом режиме; поворот сам включает максимальный режим. Диалог только для Critical."""
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from gameboost.ui import pick_dialog as dlg
    import tests.ui_demo as demo
    app_, win, ctl, procs, eng = demo.build(str(tmp_path))
    eng.set_smart(False)                               # выключенный умный режим = прежнее поведение
    eng.oc = FakeOC()
    asked = []
    monkeypatch.setattr(dlg, "confirm", lambda *a, **k: asked.append(a[1]) or False)
    win.refresh()
    h = win.home
    eng.set_mode("balanced")
    win.refresh()
    assert h.knob.is_active()                          # сбалансированный, а ручка всё равно доступна
    h.knob.level_requested.emit(2)
    assert asked == [] and eng.store.settings.mode == "max" and eng.snapshot()["oc"]["applied"] == 2
    h.knob.level_requested.emit(4)                     # Critical: спрашиваем, отказ -> остаётся Medium
    assert len(asked) == 1 and eng.snapshot()["oc"]["applied"] == 2
    monkeypatch.setattr(dlg, "confirm", lambda *a, **k: True)
    h.knob.level_requested.emit(4)
    assert eng.snapshot()["oc"]["applied"] == 4
    h.knob.level_requested.emit(0)
    assert eng.snapshot()["oc"]["applied"] == 0 and eng.store.settings.mode == "max"
    eng.shutdown()
    assert app is not None


def test_energy_meter_accumulates_and_resets(tmp_path):
    from gameboost import energy
    t = [0.0]
    st = Store(tmp_path / "cfg")
    st.settings.tariff, st.settings.currency = 25.0, "T"
    m = energy.EnergyMeter(st, clock=lambda: t[0])
    sample = {"gpu": {"power": 88.0}, "cpu_power": 0.0 + 30.0, "bat_plugged": True}   # 12 + 88 + 30 = 130 W
    for _ in range(3601):
        m.add_sample(sample)
        t[0] += 1.0
    assert abs(m.total_wh - 130.0) < 0.5 and m.source == "estimate"
    assert abs(m.cost() - 3.25) < 0.02                          # 0.13 кВт·ч * 25
    t[0] += 100                                                 # сон: разрыв не считаем
    m.add_sample(sample)
    assert abs(m.total_wh - 130.0) < 0.5
    assert Store(tmp_path / "cfg").settings.energy_wh > 0       # сохраняется на диск
    m.reset()
    assert m.total_wh == 0 and Store(tmp_path / "cfg").settings.energy_wh == 0


def test_energy_battery_is_exact_and_overlay_line():
    from gameboost import energy
    w, src = energy.estimate_watts({"bat_watts": 41.5, "bat_charging": False, "bat_plugged": False})
    assert (w, src) == (41.5, "battery")

    class E:
        watts, source, total_wh = 41.5, "battery", 2500.0

        def cost(self):
            return 62.5
    text = " ".join(format_lines({}, {}, None, True, energy=E(), tariff=25, currency="T"))
    assert "2.50" in text and "62.50 T" in text and "42" in text


def test_oc_removed_on_overheat(tmp_path):
    oc = FakeOC()
    oc.temp = 70
    oc.temperature = lambda: oc.temp
    eng = make_engine(tmp_path, oc)
    eng.set_mode("max")
    eng.set_oc_level(3)
    assert eng.snapshot()["oc"]["applied"] == 3
    oc.temp = gpuoc.TEMP_LIMIT_C
    eng._sync_oc(2000.0)
    o = eng.snapshot()["oc"]
    assert o["applied"] == 0 and o["error"] == "hot" and o["level"] == 0 and oc.calls[-1] == "reset"
    eng._sync_oc(3000.0)                               # сам обратно не включается
    assert eng.snapshot()["oc"]["applied"] == 0
    oc.temp = 60
    eng.set_oc_level(1)                                # только вручную
    assert eng.snapshot()["oc"]["applied"] == 1


def test_cleanup_runs_every_step(tmp_path):
    from gameboost import cleanup
    from gameboost.config import Store
    store = Store(tmp_path)
    store.settings.orig_saved, store.settings.orig_cpu_ac = True, 90       # программа не успела вернуть питание сама
    from gameboost.power import DryRunPower

    class Auto:
        calls = []

        def set_autostart(self, on):
            self.calls.append(("auto", on))

        def set_watchdog(self, on):
            raise RuntimeError("нет планировщика")          # сбой одного шага не мешает остальным
    oc, power, auto = FakeOC(), DryRunPower(), Auto()
    class Fan:
        available, calls = True, []

        def apply(self, level):
            self.calls.append(level)
            return "ok"
    fan = Fan()
    done = cleanup.run(power=power, oc=oc, autostart=auto, fan=fan, store=store)
    assert auto.calls == [("auto", False)] and "watchdog" not in done
    assert fan.calls == [0] and "fan" in done
    assert oc.calls == ["reset"] and power.history[-1].name == "default" and power.history[-1].cpu_ac == 90


def test_windows_admin_task_matches_this_copy(monkeypatch, tmp_path):
    """Windows: тихий перезапуск с правами только через задачу, которая запускает именно эту копию программы."""
    from gameboost.ui import elevate
    xml = ('<Task><Actions Context="Author"><Exec><Command>"C:\\Program Files\\PlayBoosted\\PlayBoosted.exe"</Command>'
           '<Arguments>--elevated</Arguments></Exec></Actions></Task>')
    assert elevate.task_xml_command(xml) == ("C:\\Program Files\\PlayBoosted\\PlayBoosted.exe", "--elevated")

    class R:
        def __init__(self, rc, out=""):
            self.returncode, self.stdout = rc, out
    calls = []
    monkeypatch.setattr(elevate.sys, "platform", "win32")
    monkeypatch.setattr(elevate, "_exe_and_args", lambda: (str(tmp_path / "PlayBoosted.exe"), []))
    monkeypatch.setattr(elevate, "protected", lambda: True)
    import subprocess
    mine = f"<Command>{tmp_path / 'PlayBoosted.exe'}</Command><Arguments>--elevated</Arguments>"
    monkeypatch.setattr(subprocess, "run", lambda a, **k: calls.append(a) or R(0, mine))
    assert elevate.admin_task_ok() is True
    other = "<Command>D:\\old\\PlayBoosted.exe</Command><Arguments>--elevated</Arguments>"
    monkeypatch.setattr(subprocess, "run", lambda a, **k: R(0, other))
    assert elevate.admin_task_ok() is False                 # задача от старой копии: не пользуемся
    monkeypatch.setattr(subprocess, "run", lambda a, **k: R(1))
    assert elevate.admin_task_ok() is False
    monkeypatch.setattr(elevate, "is_admin", lambda: True)
    made, xmls = [], []

    def run(a, **k):
        made.append(a)
        if "/XML" in a and a[1] == "/Create":
            xmls.append(open(a[a.index("/XML") + 1], encoding="utf-16").read())
        return R(0 if a[1] == "/Create" else 1)
    monkeypatch.setattr(subprocess, "run", run)
    assert elevate.ensure_admin_task() is True
    create = made[-1]
    assert "schtasks" in create[0] and create[1:3] == ["/Create", "/TN"] and create[3].startswith("PlayBoostedAdmin-")
    x = xmls[0]
    assert "HighestAvailable" in x and "InteractiveToken" in x and "<Arguments>--elevated</Arguments>" in x
    assert "<DisallowStartIfOnBatteries>false" in x and "<StopIfGoingOnBatteries>false" in x and "PT0S" in x
    assert not list(tmp_path.glob("*.xml"))                 # временный файл убран
    # из папки, куда могут писать обычные программы, тихого запуска с правами нет, а старая задача удаляется
    monkeypatch.setattr(elevate, "protected", lambda: False)
    made.clear()
    assert elevate.ensure_admin_task() is False and elevate.admin_task_ok() is False
    assert made and all(a[1] == "/Delete" for a in made)


def test_protected_folder_check():
    from gameboost import wintasks as w
    exe, roots = r"C:\Program Files\PlayBoosted\PlayBoosted.exe", [r"C:\Program Files"]
    admin, users = (0, 0, 0x1F01FF, "S-1-5-32-544"), (0, 0, 0x1200A9, "S-1-5-32-545")
    good = lambda p: [admin, users, (0, 0x0B, 0x10000000, "S-1-3-0")]     # noqa: E731
    assert w.is_protected(exe, roots, good)
    assert w.is_protected(exe.upper(), roots, good)
    assert not w.is_protected(r"C:\Users\me\AppData\Local\Programs\PlayBoosted\PlayBoosted.exe", roots, good)
    assert not w.is_protected(r"C:\Program Files Fake\PlayBoosted.exe", roots, good)
    assert not w.is_protected(r"C:\Program Files\..\Users\me\PlayBoosted.exe", roots, good)
    # папка вроде Steam: внутри Program Files, но пользователям разрешена запись
    bad = lambda p: good(p) + ([] if p.endswith(".exe") else [(0, 0x03, 0x1301BF, "S-1-5-32-545")])      # noqa: E731
    assert not w.is_protected(exe, roots, bad)

    def boom(p):
        raise OSError("нет доступа")
    assert not w.is_protected(exe, roots, boom)


@pytest.mark.skipif(sys.platform != "win32", reason="настоящий планировщик Windows")
def test_real_windows_task_works_on_battery(tmp_path):
    import subprocess

    from gameboost import wintasks as w
    name = "PlayBoostedTest"
    try:
        assert w.create_task(name, w.task_xml(r"C:\Windows\System32\cmd.exe", "/c exit & rem", w.user_id(), every_min=5))
        x = subprocess.run(["schtasks", "/Query", "/TN", name, "/XML"], capture_output=True, text=True).stdout
        assert "<StopIfGoingOnBatteries>false" in x and "<DisallowStartIfOnBatteries>false" in x and "PT5M" in x
    finally:
        subprocess.run(["schtasks", "/Delete", "/TN", name, "/F"], capture_output=True)
    assert w.is_protected(r"C:\Program Files\Windows Defender\MpCmdRun.exe")
    f = tmp_path / "a.exe"
    f.write_bytes(b"x")
    assert not w.is_protected(str(f)) and not w.is_protected(str(f), roots=[str(tmp_path)])

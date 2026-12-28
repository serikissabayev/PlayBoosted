"""Умный режим: всё решает сама программа; выключенный умный режим = прежнее поведение."""
from __future__ import annotations

from gameboost import fan as fanmod
from gameboost import smart as smartmod
from gameboost.config import Game, Store
from gameboost.engine import Engine
from gameboost.procs import ProcInfo
from tests.test_ui_smoke import ui  # noqa: F401


class OC:
    available, vendor, name = True, "NVIDIA", "Fake RTX"

    def __init__(self):
        self.cur, self.temp, self.cap, self.caps = 0, 60, 0, []

    def apply(self, pct):
        self.cur = int(pct) * 30
        return "ok", self.cur

    def reset(self):
        self.cur = 0
        return True

    def current_offset(self):
        return self.cur

    def temperature(self):
        return self.temp

    def set_clock_cap(self, pct):
        self.cap = pct
        self.caps.append(pct)
        return True


class Fan:
    available, name, hint, levels = True, "Fake", "", (0, 1, 2, 3)

    def __init__(self):
        self.cur = 0

    def apply(self, lv):
        self.cur = lv
        return "ok"

    def drifted(self, lv):
        return False

    def rpm(self):
        return []


class Env:
    def __init__(self, tmp_path, smart=True, games=()):
        from gameboost.gpu import FakeGpuMonitor
        from gameboost.power import DryRunPower
        self.t = [1000.0]
        self.procs: dict[int, ProcInfo] = {}
        self.store = Store(tmp_path / "cfg")
        self.store.settings.smart = smart
        for g in games:
            self.store.add_game(g)
        self.gpu = FakeGpuMonitor()
        self.oc, self.fan = OC(), Fan()
        self.bat = None
        self.crash = False
        self.tdr = False
        self.e = Engine(self.store, DryRunPower(), self.gpu, lister=lambda: list(self.procs.values()),
                        clock=lambda: self.t[0], state_file=tmp_path / "st.json", oc=self.oc, fan=self.fan,
                        temps=lambda: (self.oc.temp, 50))
        self.e.battery_probe = lambda: self.bat
        self.e.crash_probe = lambda sec, exe: self.crash
        self.e.tdr_probe = lambda sec: self.tdr
        self.e.start()

    def run(self, pid, exe, ctime=1.0):
        name = exe.replace("\\", "/").rsplit("/", 1)[-1]
        self.procs[pid] = ProcInfo(pid, name, exe, ctime)

    def stop(self, pid):
        self.procs.pop(pid, None)

    def tick(self, sec=2.0, n=1):
        for _ in range(n):
            self.t[0] += sec
            self.e.tick()


def _game(gid="g1", name="Cyber Game", exe=r"C:\Games\cyber\cyber.exe"):
    return Game(id=gid, name=name, exes=[exe], source="steam")


# ------------------------------------------------------------------ выключен = как раньше
def test_smart_off_is_old_behaviour(tmp_path):
    env = Env(tmp_path, smart=False, games=[_game()])
    env.e.set_mode("max")
    g = env.store.games["g1"]
    g.oc_level, g.oc_ceiling = 2, 4                    # даже если что-то запомнено — не используется
    env.bat = (False, 5)
    env.run(10, r"C:\Games\cyber\cyber.exe")
    env.tick(n=3)
    snap = env.e.snapshot()
    assert snap["effective"] == "max" and snap["oc"]["applied"] == 0      # запомненный разгон не работает, батарея не важна
    assert env.oc.caps == [] and env.fan.cur == 0
    env.oc.temp = 85
    env.tick(n=3)
    assert env.fan.cur == 0                             # кулер сам не включается
    env.gpu.values = {77: 90.0}
    env.run(77, r"C:\Other\new.exe", 2.0)
    env.tick(n=6)
    evs = env.e.pop_unknown()
    assert evs and evs[0]["auto"] is False             # новая игра: как раньше, вопрос в окне


# ------------------------------------------------------------------ разгон по играм
def test_per_game_overclock(tmp_path):
    env = Env(tmp_path, games=[_game()])
    env.e.set_mode("max")
    env.run(10, r"C:\Games\cyber\cyber.exe")
    env.tick()
    assert env.e.snapshot()["oc"]["applied"] == 0
    env.e.set_oc_level(2)                              # повернул ручку во время игры: уровень этой игры
    assert env.store.settings.oc_level == 0 and env.store.games["g1"].oc_level == 2
    env.tick()
    assert env.e.snapshot()["oc"]["applied"] == 2 and env.oc.cur == 150
    env.stop(10)
    env.tick(n=5)
    assert env.oc.cur == 0 and env.e.applied == "balanced"      # игра закрыта — разгон снят
    env.e.set_mode("max")
    env.run(11, r"C:\Games\cyber\cyber.exe", 5.0)
    env.tick()
    assert env.oc.cur == 150                           # снова запустил — разгон сам
    assert env.e.snapshot()["oc"]["level"] == 2        # ручка показывает реальный уровень


def test_heat_steps_down_and_remembers(tmp_path):
    env = Env(tmp_path, games=[_game()])
    env.e.set_mode("max")
    env.store.games["g1"].oc_level = 3
    env.run(10, r"C:\Games\cyber\cyber.exe")
    env.tick()
    assert env.e.oc_applied == 3
    env.oc.temp = smartmod.STEP_DOWN_C
    env.tick()
    env.tick()
    g = env.store.games["g1"]
    assert env.e.oc_applied == 2 and g.oc_ceiling == 2 and g.oc_level == 2
    notes = list(env.e.smart_notes)
    assert notes and notes[-1]["action"] == "leave" and notes[-1]["game_id"] == "g1"
    env.tick(n=3)                                      # не чаще раза в 45 с
    assert env.e.oc_applied == 2
    env.oc.temp = 87                                   # предохранитель: снять полностью
    env.tick()
    assert env.oc.cur == 0 and env.e.oc_error == "hot" and g.oc_ceiling == 1
    env.tick(n=5)
    assert env.oc.cur == 0                             # пока горячо — не возвращаем
    env.oc.temp = 70
    env.tick(sec=30, n=5)
    assert env.e.oc_error == "" and env.e.oc_applied == 1    # остыло и прошло 2 минуты: по памяти, не выше потолка


def test_crash_lowers_next_time(tmp_path):
    env = Env(tmp_path, games=[_game()])
    env.e.set_mode("max")
    env.store.games["g1"].oc_level = 2
    env.run(10, r"C:\Games\cyber\cyber.exe")
    env.tick()
    assert env.e.oc_applied == 2
    env.crash = True
    env.stop(10)
    env.tick()
    g = env.store.games["g1"]
    assert g.oc_ceiling == 1 and g.oc_level == 1
    env.crash = False
    env.run(11, r"C:\Games\cyber\cyber.exe", 5.0)
    env.tick(n=2)
    assert env.e.oc_applied == 1


def test_driver_reset_during_game_steps_down(tmp_path):
    env = Env(tmp_path, games=[_game()])
    env.e.set_mode("max")
    env.store.games["g1"].oc_level = 3
    env.run(10, r"C:\Games\cyber\cyber.exe")
    env.tick()
    env.tdr = True
    env.tick(sec=16)
    env.tick()
    assert env.e.oc_applied == 2 and env.store.games["g1"].oc_ceiling == 2


def test_user_override_raises_ceiling(tmp_path):
    env = Env(tmp_path, games=[_game()])
    env.e.set_mode("max")
    g = env.store.games["g1"]
    g.oc_level, g.oc_ceiling = 1, 1
    env.run(10, r"C:\Games\cyber\cyber.exe")
    env.tick()
    env.e.set_oc_level(3)                              # человек сам повернул выше — он главнее
    env.tick()
    assert g.oc_ceiling == 3 and env.e.oc_applied == 3


# ------------------------------------------------------------------ батарея
def test_low_battery(tmp_path):
    env = Env(tmp_path, games=[_game()])
    env.e.set_mode("max")
    env.store.games["g1"].oc_level = 2
    env.run(10, r"C:\Games\cyber\cyber.exe")
    env.tick()
    assert env.e.applied == "max" and env.oc.cur == 150
    env.bat = (False, 15)
    env.tick()
    assert env.e.applied == "balanced" and env.oc.cur == 0 and env.e.snapshot()["smart"]["battery_low"]
    env.bat = (True, 16)
    env.tick()
    assert env.e.applied == "max" and env.oc.cur == 150


def test_low_battery_overrides_only_older_choice(tmp_path):
    env = Env(tmp_path, games=[_game()])
    env.run(10, r"C:\Games\cyber\cyber.exe")
    env.tick()
    env.e.set_mode("max")
    env.bat = (False, 19)
    env.tick()
    assert env.e.applied == "balanced"                 # максимум выбрали раньше, чем села батарея
    env.e.set_mode("max")
    env.tick(n=10)
    assert env.e.applied == "max" and env.oc.cur == 0  # а это уже осознанно; разгона от севшей батареи нет
    env.e.set_mode("saver")
    env.tick(n=10)
    assert env.e.applied == "saver"


def test_low_battery_without_game_keeps_chosen_mode(tmp_path):
    env = Env(tmp_path)
    env.bat = (False, 10)
    env.e.set_mode("saver")
    env.tick(n=3)
    assert env.e.applied == "saver"


# ------------------------------------------------------------------ разгон и три режима
def test_overclock_only_in_max(tmp_path):
    env = Env(tmp_path, games=[_game()])
    env.e.set_mode("max")
    env.store.games["g1"].oc_level = 2
    env.run(10, r"C:\Games\cyber\cyber.exe")
    env.tick()
    assert env.oc.cur == 150
    env.e.set_mode("balanced")                         # увёл игру в другой режим — разгон снят
    assert env.oc.cur == 0 and env.e.snapshot()["oc"]["level"] == 0
    env.e.set_mode("max")
    assert env.oc.cur == 150                           # вернул максимум — запомненный разгон вернулся
    assert env.e.snapshot()["oc"]["level"] == 2


def test_remembered_overclock_works_when_max_is_chosen(tmp_path):
    env = Env(tmp_path, games=[_game()])
    env.store.games["g1"].oc_level = 2
    env.e.set_mode("max")
    env.tick()
    assert env.oc.cur == 0
    env.run(10, r"C:\Games\cyber\cyber.exe")
    env.tick()
    assert env.oc.cur == 150
    env.oc.temp = smartmod.STEP_DOWN_C                 # ступень ниже запоминается игре, а не режиму
    env.tick()
    env.tick()
    assert env.e.oc_applied == 1 and env.store.settings.oc_level == 0


# ------------------------------------------------------------------ кулер
def test_fan_boost_in_hot_game_only_when_auto(tmp_path):
    env = Env(tmp_path, games=[_game()])
    env.run(10, r"C:\Games\cyber\cyber.exe")
    env.tick()
    env.oc.temp = smartmod.FAN_BOOST_C
    env.tick()
    assert env.fan.cur == fanmod.MAX and env.e.snapshot()["smart"]["fan_boost"]
    assert env.store.settings.fan_level == fanmod.AUTO  # выбор человека не меняется
    env.oc.temp = smartmod.FAN_CALM_C
    env.tick()
    assert env.fan.cur == fanmod.AUTO
    env.e.set_fan_level(fanmod.LOW)                    # человек сам выбрал «Низкий» — умный режим не спорит
    env.oc.temp = 81
    env.tick()
    assert env.fan.cur == fanmod.LOW


# ------------------------------------------------------------------ выход, пауза, выключение
def test_clock_cap_restored_after_crash(tmp_path):
    env = Env(tmp_path)
    env.store.settings.clock_dirty = True
    env.store.save()
    env2 = Env(tmp_path)
    assert env2.oc.caps == [0] and env2.store.settings.clock_dirty is False


# ------------------------------------------------------------------ окно
def test_ui_auto_add_and_not_a_game(ui):
    app, win, ctl, procs, eng = ui
    added = []
    ctl_add = ctl.add_running
    ctl.add_running = lambda *a, **k: added.append(a) or ctl_add(*a, **k)
    ignored = []
    ctl.ignore_process = lambda name: ignored.append(name) or []
    ctl.store.settings.smart = True
    eng.unknown_events.append({"name": "NewGame", "exe": r"C:\G\new.exe", "proc": "new.exe", "auto": True})
    win.refresh()
    assert added and added[0][0] == "new.exe"
    t = win._toast_label
    assert t.isVisible() and t.btn.isVisible() and "NewGame" in t.text.text()
    t.btn.click()
    assert ignored == ["new.exe"]


def test_ui_smart_note_leave_button(ui):
    app, win, ctl, procs, eng = ui
    gid = next(iter(ctl.store.games))
    left = []
    eng.leave_game_alone = lambda g: left.append(g) or "X"
    eng.smart_notes.append({"text": "X: разгон снижен", "game_id": gid, "action": "leave"})
    win.refresh()
    t = win._toast_label
    assert t.btn.isVisible()
    t.btn.click()
    assert left == [gid]


def test_ui_smart_checkbox(ui):
    app, win, ctl, procs, eng = ui
    c = win.settings.c_smart
    assert c.isChecked() == ctl.store.settings.smart
    c.setChecked(False)
    assert ctl.store.settings.smart is False
    c.setChecked(True)
    assert ctl.store.settings.smart is True


def test_helper_clock_command(monkeypatch):
    from gameboost import gpuoc, roothelper
    monkeypatch.setattr(roothelper.os, "geteuid", lambda: 0, raising=False)
    for bad in (["clock", "39"], ["clock", "100"], ["clock", "-1"], ["clock"]):
        assert roothelper.main(bad) == 2
    calls = []

    class Dev:
        def __init__(self, lib):
            pass

        def set_clock_cap(self, pct):
            calls.append(pct)
            return True
    monkeypatch.setattr(gpuoc, "NvmlOC", Dev)
    monkeypatch.setattr(gpuoc, "_load_nvml", lambda: object())
    assert roothelper.main(["clock", "60"]) == 0 and roothelper.main(["clock", "0"]) == 0 and calls == [60, 0]
    monkeypatch.setattr(roothelper, "call", lambda *a: (0, "ok"))
    assert roothelper.clock_cap(60) is True


def test_nvml_clock_cap_calls():
    from gameboost import gpuoc

    class Lib:
        def __init__(self):
            self.locked, self.reset = [], 0

        def nvmlInit_v2(self): return 0
        def nvmlDeviceGetHandleByIndex_v2(self, i, h): return 0
        def nvmlDeviceGetName(self, h, b, n): b.value = b"X"; return 0
        def nvmlDeviceGetMaxClockInfo(self, h, t, ref): ref._obj.value = 2500; return 0

        def nvmlDeviceSetGpuLockedClocks(self, h, lo, hi):
            self.locked.append((lo.value, hi.value))
            return 0

        def nvmlDeviceResetGpuLockedClocks(self, h):
            self.reset += 1
            return 0
    lib = Lib()
    dev = gpuoc.NvmlOC(lib)
    assert dev.set_clock_cap(60) and lib.locked == [(210, 1500)]
    assert dev.set_clock_cap(0) and lib.reset == 1
    assert dev.set_clock_cap(100) and lib.reset == 2


# ------------------------------------------------------------------ защита без датчика и повторы
def test_overclock_removed_when_card_hides_temperature(tmp_path):
    env = Env(tmp_path, smart=False)
    env.e.set_mode("max")
    env.e.set_oc_level(3)
    env.oc.temp = None
    env.tick(n=5)
    assert env.oc.cur == 210                            # короткий провал датчика: ждём
    env.oc.temp = 60
    env.tick()
    env.oc.temp = None
    env.tick(n=17)
    assert env.oc.cur == 0 and env.e.snapshot()["oc"]["error"] == "notemp"
    env.tick(n=30)
    assert env.oc.cur == 0
    env.oc.temp = 60
    env.e.set_oc_level(1)                               # человек включил снова, датчик ожил
    env.tick(n=30)
    assert env.oc.cur == 90 and env.e.oc_error == ""


def test_quiet_fan_returns_to_auto_without_temperatures(tmp_path):
    env = Env(tmp_path)
    env.e.set_fan_level(fanmod.LOW)
    env.e._temps = lambda: (None, 50)                   # видеокарта ноутбука спит, процессор виден: держим
    env.tick(n=30)
    assert env.fan.cur == fanmod.LOW
    env.fan.on_gpu = True                               # а вентилятор самой видеокарты без её температуры — нет
    env.tick(n=20)
    assert env.fan.cur == fanmod.AUTO and env.e.fan_note == "notemp"


def test_stuck_overclock_is_retried_while_paused(tmp_path):
    env = Env(tmp_path)
    env.e.set_mode("max")
    env.e.set_oc_level(3)
    env.tick()
    real, calls = env.oc.reset, []
    env.oc.reset = lambda: calls.append(1) or (real() if len(calls) > 2 else False)

    class Away:
        reason = "other"

        def active(self):
            return False
    env.e.session = Away()
    env.tick()
    assert env.oc.cur == 210
    env.tick(n=10)
    assert env.oc.cur == 0 and len(calls) == 3


def test_idle_does_not_wake_the_card(tmp_path):
    env = Env(tmp_path, games=[_game()])
    env.tick()
    calls = []
    env.e._temps = None
    env.oc.temperature = lambda: calls.append("t") or 60
    env.oc.current_offset = lambda: calls.append("o") or 0
    env.tick(n=30)
    assert calls == []
    env.run(10, r"C:\Games\cyber\cyber.exe")
    env.tick()
    assert calls


def test_overclock_in_game_stays_with_the_game(tmp_path):
    """Уровень, поставленный в игре, не остаётся на рабочем столе; Critical в игре тоже работает."""
    env = Env(tmp_path, games=[_game()])
    env.e.set_mode("max")
    env.run(10, r"C:\Games\cyber\cyber.exe")
    env.tick()
    env.e.set_oc_level(4)
    assert env.oc.cur == 300 and env.store.games["g1"].oc_level == 3
    env.e.set_oc_level(2)
    assert env.oc.cur == 150
    env.stop(10)
    env.tick(n=3)
    assert env.oc.cur == 0


def test_after_game_everything_is_quiet(tmp_path):
    """Разгон, включённый до игры, после неё тоже снимается, и ручка стоит на OFF."""
    env = Env(tmp_path, games=[_game()])
    env.e.set_mode("max")
    env.e.set_oc_level(3)
    env.run(10, r"C:\Games\cyber\cyber.exe")
    env.tick()
    assert env.oc.cur == 210
    env.stop(10)
    env.tick(n=5)
    snap = env.e.snapshot()
    assert env.oc.cur == 0 and snap["effective"] == "balanced" and snap["oc"]["level"] == 0
    assert env.store.settings.oc_level == 0


def test_hot_card_is_not_overclocked_even_for_a_second(tmp_path):
    for smart in (True, False):
        env = Env(tmp_path / str(smart), smart=smart)
        env.e.set_mode("max")
        env.oc.temp = 90
        applied = []
        real = env.oc.apply
        env.oc.apply = lambda pct, real=real, applied=applied: applied.append(pct) or real(pct)
        env.e.set_oc_level(2)
        env.tick(n=3)
        env.oc.temp = 80                                # ещё не остыла
        env.tick(n=3)
        assert applied == [] and env.e.oc_error == "hot"
        env.oc.temp = 60
        env.tick(n=2)
        assert applied == [5] and env.oc.cur == 150

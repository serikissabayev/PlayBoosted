import os

import pytest

from gameboost.config import Game, Store, make_id
from gameboost.engine import Engine
from gameboost.gpu import FakeGpuMonitor
from gameboost.power import (DryRunPower, OVERLAY_EFFICIENCY, OVERLAY_PERFORMANCE, OVERLAY_BALANCED)
from gameboost.procs import ProcInfo

GAME_EXE = r"D:\Games\Cool\cool.exe"


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t

    def adv(self, s):
        self.t += s


@pytest.fixture
def env(tmp_path):
    store = Store(tmp_path / "cfg")
    store.settings.mode = "saver"
    store.settings.gpu_hold_sec = 8
    store.settings.poll_interval = 2
    power = DryRunPower()
    gpu = FakeGpuMonitor()
    clock = Clock()
    procs = {}

    def lister():
        return list(procs.values())

    eng = Engine(store, power, gpu, lister=lister, clock=clock, state_file=tmp_path / "state.json")
    eng.start()

    class E:
        pass

    e = E()
    e.store, e.power, e.gpu, e.clock, e.procs, e.eng, e.tmp = store, power, gpu, clock, procs, eng, tmp_path
    return e


def add_game(e, exe=GAME_EXE, name="Cool"):
    e.store.add_game(Game(id=make_id(exe), name=name, exes=[exe], folder=os.path.dirname(exe)))


def step(e, n=1, dt=2):
    for _ in range(n):
        e.clock.adv(dt)
        e.eng.tick()


def last_overlay(e):
    return e.power.history[-1].overlay


def test_starts_in_chosen_mode_without_cpu_limit(env):
    step(env)
    p = env.power.history[-1]
    assert p.overlay == OVERLAY_EFFICIENCY and p.cpu_ac == 100


def test_known_game_is_tracked_while_process_is_alive(env):
    add_game(env)
    step(env)
    env.procs[10] = ProcInfo(10, "cool.exe", GAME_EXE, 500.0)
    n = len(env.power.history)
    step(env)
    assert 10 in env.eng.tracked
    env.gpu.values = {10: 0.0}                            # пауза, лёгкая сцена: игра всё равно запущена
    step(env, 30)
    assert 10 in env.eng.tracked
    del env.procs[10]
    step(env)
    assert not env.eng.tracked and len(env.power.history) == n      # режим питания игра не трогала


def test_pid_reuse_is_detected(env):
    add_game(env)
    env.procs[10] = ProcInfo(10, "cool.exe", GAME_EXE, 500.0)
    step(env)
    env.procs[10] = ProcInfo(10, "notepad.exe", r"C:\x\notepad.exe", 900.0)  # тот же PID, другой процесс
    step(env, 5)
    assert not env.eng.tracked and last_overlay(env) == OVERLAY_EFFICIENCY


def test_live_detection_needs_sustained_load(env):
    env.procs[20] = ProcInfo(20, "mystery.exe", r"E:\torrent\mystery.exe", 500.0)
    env.gpu.values = {20: 90.0}
    step(env, 2)                          # 4 секунды < 8
    assert not env.eng.tracked
    env.gpu.values = {20: 0.0}
    step(env, 5)                          # всплеск закончился
    env.gpu.values = {20: 90.0}
    step(env, 2)
    assert not env.eng.tracked            # таймер сбросился
    step(env, 5)
    assert 20 in env.eng.tracked
    ev = env.eng.pop_unknown()
    assert ev and ev[0]["name"] == "mystery"
    # дальше нагрузка пропала, процесс жив: игра держится
    env.gpu.values = {20: 0.0}
    step(env, 40)
    assert 20 in env.eng.tracked
    del env.procs[20]
    step(env, 6)
    assert not env.eng.tracked


def test_short_dips_do_not_reset_timer(env):
    env.procs[20] = ProcInfo(20, "mystery.exe", r"E:\m\mystery.exe", 500.0)
    for v in [90, 90, 5, 90, 90, 90]:     # один провал на 2с (меньше GRACE)
        env.gpu.values = {20: float(v)}
        step(env)
    assert 20 in env.eng.tracked


def test_excluded_process_is_never_caught(env):
    env.procs[30] = ProcInfo(30, "chrome.exe", r"C:\Program Files\Google\chrome.exe", 500.0)
    env.gpu.values = {30: 99.0}
    step(env, 20)
    assert not env.eng.tracked and last_overlay(env) == OVERLAY_EFFICIENCY


def test_windows_system_processes_skipped(env, monkeypatch):
    monkeypatch.setenv("SystemRoot", r"C:\Windows")
    if os.sep != "\\":
        pytest.skip("проверка путей Windows")
    env.procs[31] = ProcInfo(31, "svc.exe", r"C:\Windows\System32\svc.exe", 500.0)
    env.gpu.values = {31: 99.0}
    step(env, 20)
    assert not env.eng.tracked


def test_disabled_game_not_tracked(env):
    add_game(env)
    env.store.set_enabled(make_id(GAME_EXE), False)
    env.procs[10] = ProcInfo(10, "cool.exe", GAME_EXE, 500.0)
    step(env, 3)
    assert not env.eng.tracked


def test_no_exe_access_matches_by_name(env):
    add_game(env)
    env.procs[10] = ProcInfo(10, "cool.exe", "", 500.0)  # античит скрыл путь
    step(env)
    assert 10 in env.eng.tracked


def test_apply_failure_retries_and_recovers(env):
    step(env)
    env.power.fail = True
    env.eng.set_mode("max")
    step(env, 2)
    assert env.eng.snapshot()["power_ok"] is False
    env.power.fail = False
    step(env, 6)
    assert last_overlay(env) == OVERLAY_PERFORMANCE
    assert env.eng.snapshot()["power_ok"] is True


def test_state_restored_after_restart(env):
    add_game(env)
    env.procs[10] = ProcInfo(10, "cool.exe", GAME_EXE, 500.0)
    step(env)
    # «падение» программы: новый движок читает state.json
    eng2 = Engine(env.store, DryRunPower(), FakeGpuMonitor(), lister=lambda: list(env.procs.values()),
                  clock=env.clock, state_file=env.tmp / "state.json")
    eng2.start()
    assert 10 in eng2.tracked
    eng2.tick()
    assert 10 in eng2.tracked and eng2.power.history[-1].overlay == OVERLAY_EFFICIENCY


def test_restart_with_dead_game_goes_quiet(env):
    add_game(env)
    env.procs[10] = ProcInfo(10, "cool.exe", GAME_EXE, 500.0)
    step(env)
    del env.procs[10]
    eng2 = Engine(env.store, DryRunPower(), FakeGpuMonitor(), lister=lambda: list(env.procs.values()),
                  clock=env.clock, state_file=env.tmp / "state.json")
    eng2.start()
    eng2.tick()
    assert not eng2.tracked and eng2.power.history[-1].overlay == OVERLAY_EFFICIENCY


def test_shutdown_restores_default(env):
    step(env)
    env.eng.shutdown()
    p = env.power.history[-1]
    assert p.overlay == OVERLAY_BALANCED and p.cpu_ac == 100


def test_lister_error_does_not_crash(env):
    def boom():
        raise RuntimeError("x")
    env.eng.lister = boom
    step(env, 3)


def test_removing_game_from_list_drops_running_tracking(env):
    add_game(env)
    env.procs[10] = ProcInfo(10, "cool.exe", GAME_EXE, 500.0)
    step(env)
    env.store.remove_game(make_id(GAME_EXE))
    step(env, 6)
    assert not env.eng.tracked and last_overlay(env) == OVERLAY_EFFICIENCY and env.power.history[-1].cpu_ac == 100


def test_candidates_groups_by_exe_and_marks_tracked(env):
    add_game(env)
    env.procs[10] = ProcInfo(10, "cool.exe", GAME_EXE, 500.0)
    env.procs[11] = ProcInfo(11, "cool.exe", GAME_EXE, 501.0)       # второй процесс того же exe
    env.procs[12] = ProcInfo(12, "other.exe", r"E:\x\other.exe", 502.0)
    env.gpu.values = {10: 12.0, 12: 55.0}
    step(env)
    rows = {r["name"]: r for r in env.eng.candidates()}
    assert rows["cool.exe"]["tracked"] == "Cool" and sorted(rows["cool.exe"]["pids"]) == [10, 11]
    assert rows["other.exe"]["gpu"] == 55.0 and rows["other.exe"]["tracked"] == ""


def test_candidates_hide_gameboost_itself(env):
    env.procs[1] = ProcInfo(1, "GameBoost.exe", r"C:\P\GameBoost.exe", 1.0)
    assert not any(r["name"].lower() == "gameboost.exe" for r in env.eng.candidates())


def test_drop_name_stops_game_mode(env):
    env.procs[20] = ProcInfo(20, "mystery.exe", r"E:\m\mystery.exe", 500.0)
    env.gpu.values = {20: 90.0}
    step(env, 6)
    assert 20 in env.eng.tracked
    env.store.add_exclusion("mystery.exe")
    assert env.eng.drop_name("mystery.exe") == 1
    env.gpu.values = {}
    step(env, 6)
    assert last_overlay(env) == OVERLAY_EFFICIENCY and env.power.history[-1].cpu_ac == 100


# ---------------------------------------------------------------- три режима питания
def play(e, pid=10):
    add_game(e)
    e.procs[pid] = ProcInfo(pid, "cool.exe", GAME_EXE, 500.0)
    step(e)
    assert e.eng.tracked


def test_three_modes_match_the_system_ones(env):
    for mode, overlay in (("max", OVERLAY_PERFORMANCE), ("balanced", OVERLAY_BALANCED), ("saver", OVERLAY_EFFICIENCY)):
        env.eng.set_mode(mode)
        p = env.power.history[-1]
        assert p.overlay == overlay and (p.cpu_ac, p.cpu_dc) == (100, 100)
        step(env, 10)
        assert last_overlay(env) == overlay and env.store.settings.mode == mode
    with pytest.raises(ValueError):
        env.eng.set_mode("auto")


@pytest.mark.parametrize("base,after", [("saver", "saver"), ("balanced", "balanced"), ("max", "balanced")])
def test_mode_during_and_after_game(env, base, after):
    """Запуск игры режим не трогает. После игры максимальный сменяется сбалансированным, остальные остаются."""
    env.eng.set_mode(base)
    n = len(env.power.history)
    play(env)
    step(env, 10)
    assert env.eng.applied == base and len(env.power.history) == n
    del env.procs[10]
    step(env, 2)
    assert env.eng.applied == base                        # вдруг лаунчер перезапускает игру
    step(env, 3)
    assert env.eng.applied == after and env.store.settings.mode == after


def test_quick_relaunch_or_new_choice_cancels_reset(env):
    env.eng.set_mode("max")
    play(env)
    del env.procs[10]
    step(env, 1)
    env.procs[11] = ProcInfo(11, "cool.exe", GAME_EXE, 900.0)
    step(env, 10)
    assert env.eng.applied == "max"
    del env.procs[11]
    step(env, 1)
    env.eng.set_mode("max")                               # человек сам выбрал максимальный уже после игры
    step(env, 10)
    assert env.eng.applied == "max"


def test_unlisting_running_game_is_not_closing_it(env):
    env.eng.set_mode("max")
    play(env)
    env.store.remove_game(make_id(GAME_EXE))
    step(env, 10)
    assert not env.eng.tracked and env.eng.applied == "max"


def test_game_closed_while_app_was_down(env):
    env.eng.set_mode("max")
    play(env)
    env.procs.clear()
    eng2 = Engine(env.store, DryRunPower(), FakeGpuMonitor(), lister=lambda: [], clock=env.clock,
                  state_file=env.tmp / "state.json")
    eng2.start()
    for _ in range(5):
        env.clock.adv(2)
        eng2.tick()
    assert eng2.applied == "balanced"


def test_low_battery_warning_once_per_discharge(env):
    bat = [(False, 21)]
    env.eng.battery_probe = lambda: bat[0]
    env.store.settings.smart = False                      # предупреждение от умного режима не зависит
    step(env, 3)
    ev = env.eng.low_battery_events
    assert not ev
    bat[0] = (False, 19)
    step(env, 5)
    bat[0] = (False, 20)
    step(env)
    bat[0] = (False, 12)
    step(env, 5)
    assert list(ev) == [19]
    bat[0] = (True, 12)
    step(env)
    bat[0] = (False, 12)
    step(env, 3)
    assert list(ev) == [19, 12]


def test_choice_during_game_stays_after_it(env):
    play(env)
    env.eng.set_mode("balanced")
    assert last_overlay(env) == OVERLAY_BALANCED          # сразу, хотя игра идёт
    del env.procs[10]
    step(env, 6)
    assert env.eng.applied == "balanced" and env.store.settings.mode == "balanced"


def test_system_change_is_followed(env):
    step(env)
    env.power.history.append(env.eng.profile_for("balanced"))      # человек поменял режим в самой системе
    n = len(env.power.history)
    step(env, 6)
    assert env.eng.applied == "balanced" and env.store.settings.mode == "balanced"
    assert len(env.power.history) == n                    # свой режим не навязываем


def test_system_change_during_game_is_remembered_too(env):
    play(env)
    env.power.history.append(env.eng.profile_for("balanced"))
    step(env, 6)
    assert env.eng.applied == "balanced" and env.store.settings.mode == "balanced"
    del env.procs[10]
    step(env, 6)
    assert last_overlay(env) == OVERLAY_BALANCED


def test_mode_the_system_did_not_accept_is_not_a_user_choice(env):
    """Система на каждый наш режим отвечает «сбалансированный»: выбор человека от этого не меняется."""
    env.power.current_overlay = lambda: OVERLAY_BALANCED
    env.eng.set_mode("max")
    step(env, 30)
    assert env.store.settings.mode == "max" and env.eng.applied == "max"


def test_unknown_system_mode_is_ignored(env):
    step(env)
    env.power.current_overlay = lambda: "3af9b8d9-7c97-431d-ad78-34a8bfea439f"
    step(env, 10)
    assert env.store.settings.mode == "saver" and env.eng.applied == "saver"


def test_plug_change_puts_our_mode_back(env):
    """Windows хранит режим отдельно для сети и батареи: выдернули провод — это не выбор человека."""
    bat = [(True, 80)]
    env.eng.battery_probe = lambda: bat[0]
    env.eng.set_mode("max")
    step(env)
    bat[0] = (False, 80)
    env.power.history.append(env.eng.profile_for("balanced"))      # система переставила сама
    step(env)
    assert last_overlay(env) == OVERLAY_PERFORMANCE
    env.power.history.append(env.eng.profile_for("balanced"))      # и ещё раз, с опозданием
    step(env, 7)
    assert last_overlay(env) == OVERLAY_PERFORMANCE and env.store.settings.mode == "max"


def test_cpu_limits_are_shared_by_all_modes(env):
    env.store.settings.cpu_ac, env.store.settings.cpu_dc = 70, 40
    for mode in ("saver", "balanced", "max"):
        env.eng.set_mode(mode)
        p = env.power.history[-1]
        assert (p.cpu_ac, p.cpu_dc) == (70, 40)
    env.eng.shutdown()
    assert env.power.history[-1].cpu_ac == 100            # после выхода ограничения не остаётся


def test_failed_reapply_is_retried(env):
    step(env)
    env.power.fail = True
    env.eng.reapply()
    assert env.eng.snapshot()["power_ok"] is False
    env.power.fail = False
    step(env, 6)
    assert env.eng.snapshot()["power_ok"] is True


def test_state_file_of_old_version_is_accepted(env):
    import json
    (env.tmp / "state.json").write_text(json.dumps({"applied": "light", "tracked": [
        {"pid": 10, "ctime": 500.0, "name": "cool.exe", "exe": GAME_EXE, "reason": "known", "label": "Cool",
         "since": 1.0, "profile": "light", "game_id": "x"}]}), encoding="utf-8")
    env.procs[10] = ProcInfo(10, "cool.exe", GAME_EXE, 500.0)
    eng2 = Engine(env.store, DryRunPower(), FakeGpuMonitor(), lister=lambda: list(env.procs.values()),
                  clock=env.clock, state_file=env.tmp / "state.json")
    eng2.start()
    assert 10 in eng2.tracked


# ---------------------------------------------------------------- сбои и окно
def test_window_is_not_blocked_by_slow_gpu(env):
    import threading
    import time
    env.eng.snapshot()
    gate = threading.Event()
    env.gpu.sample = lambda: gate.wait(5) and {}
    th = threading.Thread(target=env.eng.tick)
    th.start()
    time.sleep(0.05)
    t = time.monotonic()
    env.eng.snapshot()
    env.eng.set_mode("max")                               # видеокарта ещё думает, а кнопка уже работает
    took = time.monotonic() - t
    gate.set()
    th.join(5)
    assert took < 1 and env.eng.applied == "max"


def test_snapshot_while_engine_is_busy_returns_last_one(env):
    import threading
    step(env)
    first = env.eng.snapshot()
    env.eng.lock.acquire()
    got = []
    th = threading.Thread(target=lambda: got.append(env.eng.snapshot()))
    th.start()
    th.join(3)
    env.eng.lock.release()
    assert got and got[0]["setting"] == first["setting"]


def test_exit_restores_power_even_if_settings_cannot_be_saved(env):
    env.store.settings.cpu_ac = 30
    step(env)

    def boom():
        raise PermissionError("busy")
    env.store.save = boom
    env.eng.shutdown()
    p = env.power.history[-1]
    assert p.overlay == OVERLAY_BALANCED and p.cpu_ac == 100

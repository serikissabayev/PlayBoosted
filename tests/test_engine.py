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
    store.settings.gpu_hold_sec = 8
    store.settings.release_delay_sec = 6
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


def test_starts_quiet_with_cpu_30(env):
    step(env)
    p = env.power.history[-1]
    assert p.overlay == OVERLAY_EFFICIENCY and p.cpu_ac == 30


def test_known_game_switches_immediately_and_back_after_close(env):
    add_game(env)
    step(env)
    assert last_overlay(env) == OVERLAY_EFFICIENCY
    env.procs[10] = ProcInfo(10, "cool.exe", GAME_EXE, 500.0)
    step(env)
    assert last_overlay(env) == OVERLAY_PERFORMANCE
    assert env.power.history[-1].cpu_ac == 100
    # игра в паузе / лёгкая сцена: GPU ~0, но процесс жив, режим не меняется
    env.gpu.values = {10: 0.0}
    n = len(env.power.history)
    step(env, 30)
    assert last_overlay(env) == OVERLAY_PERFORMANCE and len(env.power.history) == n
    # закрыли
    del env.procs[10]
    step(env, 1)
    assert last_overlay(env) == OVERLAY_PERFORMANCE      # ещё в паузе release_delay
    step(env, 4)
    assert last_overlay(env) == OVERLAY_EFFICIENCY


def test_relaunch_via_launcher_within_delay_does_not_flap(env):
    add_game(env)
    env.procs[10] = ProcInfo(10, "cool.exe", GAME_EXE, 500.0)
    step(env)
    del env.procs[10]
    step(env, 1)
    env.procs[11] = ProcInfo(11, "cool.exe", GAME_EXE, 600.0)
    n = len(env.power.history)
    step(env, 5)
    assert len(env.power.history) == n and last_overlay(env) == OVERLAY_PERFORMANCE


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
    assert last_overlay(env) == OVERLAY_PERFORMANCE
    ev = env.eng.pop_unknown()
    assert ev and ev[0]["name"] == "mystery"
    # дальше нагрузка пропала, процесс жив: режим держится
    env.gpu.values = {20: 0.0}
    step(env, 40)
    assert last_overlay(env) == OVERLAY_PERFORMANCE
    del env.procs[20]
    step(env, 6)
    assert last_overlay(env) == OVERLAY_EFFICIENCY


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


def test_manual_modes(env):
    step(env)
    env.eng.set_mode("game")
    assert last_overlay(env) == OVERLAY_PERFORMANCE
    step(env, 10)
    assert last_overlay(env) == OVERLAY_PERFORMANCE
    env.eng.set_mode("quiet")
    assert last_overlay(env) == OVERLAY_EFFICIENCY
    add_game(env)
    env.procs[10] = ProcInfo(10, "cool.exe", GAME_EXE, 500.0)
    step(env, 3)
    assert last_overlay(env) == OVERLAY_EFFICIENCY      # принудительно тихий сильнее игры
    env.eng.set_mode("auto")
    assert last_overlay(env) == OVERLAY_PERFORMANCE


def test_apply_failure_retries_and_recovers(env):
    add_game(env)
    env.power.fail = True
    env.procs[10] = ProcInfo(10, "cool.exe", GAME_EXE, 500.0)
    step(env, 2)
    assert env.eng.snapshot()["power_ok"] is False
    env.power.fail = False
    step(env, 2)                                          # ещё в паузе повтора (10 с)
    step(env, 6)
    assert last_overlay(env) == OVERLAY_PERFORMANCE
    assert env.eng.snapshot()["power_ok"] is True


def test_external_change_is_reverted(env):
    step(env)
    env.power.history.append(env.eng.profile_for("default"))   # кто-то поставил Balanced
    step(env, 20, dt=2)
    assert last_overlay(env) == OVERLAY_EFFICIENCY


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
    assert eng2.power.history[-1].overlay == OVERLAY_PERFORMANCE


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


def test_settings_cpu_limits_used(env):
    env.store.settings.quiet_cpu_ac = 40
    env.eng.reapply() if env.eng.applied else None
    step(env)
    assert env.power.history[-1].cpu_ac == 40


# ---------------------------------------------------------------- лёгкие игры и кнопки «+»/«−»
LIGHT_EXE = r"D:\Games\Mine\javaw.exe"


def add_light(e):
    e.store.add_game(Game(id=make_id(LIGHT_EXE), name="Minecraft", exes=[LIGHT_EXE], profile="light"))


def test_light_game_uses_efficiency_overlay_but_full_cpu(env):
    add_light(env)
    env.procs[5] = ProcInfo(5, "javaw.exe", LIGHT_EXE, 100.0)
    step(env, 2)
    p = env.power.history[-1]
    assert p.overlay == OVERLAY_EFFICIENCY and p.cpu_ac == 100 and p.cpu_dc == 100
    assert env.eng.snapshot()["effective"] == "light"


def test_full_game_wins_over_light(env):
    add_light(env); add_game(env)
    env.procs[5] = ProcInfo(5, "javaw.exe", LIGHT_EXE, 100.0)
    env.procs[6] = ProcInfo(6, "cool.exe", GAME_EXE, 200.0)
    step(env, 2)
    assert last_overlay(env) == OVERLAY_PERFORMANCE
    del env.procs[6]
    step(env, 3)                                   # обычная игра закрылась, лёгкая осталась
    assert env.power.history[-1].overlay == OVERLAY_EFFICIENCY and env.power.history[-1].cpu_ac == 100


def test_light_closed_goes_back_to_quiet_30(env):
    add_light(env)
    env.procs[5] = ProcInfo(5, "javaw.exe", LIGHT_EXE, 100.0)
    step(env, 2)
    del env.procs[5]
    step(env, 6)
    p = env.power.history[-1]
    assert p.overlay == OVERLAY_EFFICIENCY and p.cpu_ac == 30


def test_switch_running_game_to_light_applies_immediately(env):
    add_game(env)
    env.procs[10] = ProcInfo(10, "cool.exe", GAME_EXE, 500.0)
    step(env)
    assert last_overlay(env) == OVERLAY_PERFORMANCE
    env.store.set_profile(make_id(GAME_EXE), "light")
    step(env)
    assert env.power.history[-1].overlay == OVERLAY_EFFICIENCY and env.power.history[-1].cpu_ac == 100


def test_removing_game_from_list_drops_running_tracking(env):
    add_game(env)
    env.procs[10] = ProcInfo(10, "cool.exe", GAME_EXE, 500.0)
    step(env)
    env.store.remove_game(make_id(GAME_EXE))
    step(env, 6)
    assert not env.eng.tracked and last_overlay(env) == OVERLAY_EFFICIENCY and env.power.history[-1].cpu_ac == 30


def test_live_caught_process_can_be_converted_to_light(env):
    env.procs[20] = ProcInfo(20, "roblox.exe", r"C:\R\roblox.exe", 500.0)
    env.gpu.values = {20: 90.0}
    step(env, 6)
    assert env.eng.tracked[20].reason == "gpu" and last_overlay(env) == OVERLAY_PERFORMANCE
    env.store.add_game(Game(id="r1", name="Roblox", exes=[r"C:\R\roblox.exe"], profile="light"))
    step(env, 2)
    assert env.eng.tracked[20].profile == "light" and env.power.history[-1].overlay == OVERLAY_EFFICIENCY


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
    assert last_overlay(env) == OVERLAY_EFFICIENCY and env.power.history[-1].cpu_ac == 30


def test_store_profile_helpers_and_preserved_on_rescan(env):
    add_game(env)
    gid = make_id(GAME_EXE)
    assert env.store.set_profile_by_exe("COOL.exe", "light") == ["Cool"]
    env.store.merge_scan([Game(id=gid, name="Cool", exes=[GAME_EXE], api="DirectX 12")])
    assert env.store.games[gid].profile == "light" and env.store.games[gid].api == "DirectX 12"
    env.store.add_game(Game(id=gid, name="Cool", exes=[GAME_EXE]))      # повторное ручное добавление
    assert env.store.games[gid].profile == "light"
    assert env.store.remove_games_by_exe_name("cool.exe") == ["Cool"] and gid not in env.store.games

import os, shutil, subprocess, time
import psutil
from gameboost.config import Game, Store, make_id
from gameboost.engine import Engine
from gameboost.gpu import FakeGpuMonitor
from gameboost.power import DryRunPower, OVERLAY_PERFORMANCE, OVERLAY_EFFICIENCY


def test_real_process_lifecycle(tmp_path):
    exe_copy = tmp_path / "fakegame.exe"
    shutil.copy(shutil.which("sleep"), exe_copy)
    os.chmod(exe_copy, 0o755)
    store = Store(tmp_path / "cfg")
    store.settings.mode = "saver"
    store.settings.release_delay_sec = 1
    store.add_game(Game(id=make_id(str(exe_copy)), name="FakeGame", exes=[str(exe_copy)]))
    power = DryRunPower()
    eng = Engine(store, power, FakeGpuMonitor(), state_file=tmp_path / "st.json")
    eng.start()
    eng.tick()
    assert power.history[-1].overlay == OVERLAY_EFFICIENCY
    proc = subprocess.Popen([str(exe_copy), "60"])
    try:
        time.sleep(0.3)
        eng.tick()
        assert power.history[-1].overlay == OVERLAY_PERFORMANCE
        assert [t.label for t in eng.tracked.values()] == ["FakeGame"]
    finally:
        proc.kill(); proc.wait()
    eng.tick()
    time.sleep(1.2)
    eng.tick()
    assert power.history[-1].overlay == OVERLAY_EFFICIENCY

"""Несколько учётных записей: работает только копия в активной незаблокированной сессии."""
from __future__ import annotations

from gameboost import fan as fanmod
from gameboost import session as sessmod
from gameboost.config import Store
from gameboost.engine import Engine


class Probe:
    def __init__(self):
        self.state = (True, False)                     # (активна, заблокирована)

    def __call__(self):
        return self.state


class OC:
    available, vendor, name = True, "NVIDIA", "Fake"

    def __init__(self):
        self.cur = 0

    def apply(self, pct):
        self.cur = int(pct) * 30
        return "ok", self.cur

    def reset(self):
        self.cur = 0
        return True

    def current_offset(self):
        return self.cur

    def temperature(self):
        return 60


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


def _eng(tmp_path):
    from gameboost.gpu import FakeGpuMonitor
    from gameboost.power import DryRunPower
    clock = [1000.0]
    probe = Probe()
    store = Store(tmp_path / "cfg")
    power = DryRunPower()
    applied = []
    orig = power.apply
    power.apply = lambda prof: applied.append(prof.overlay) or orig(prof)
    e = Engine(store, power, FakeGpuMonitor(), lister=lambda: [], clock=lambda: clock[0],
               state_file=tmp_path / "st.json", oc=OC(), fan=Fan(), temps=lambda: (50, 50),
               session=sessmod.SessionWatch(probe, interval=0, clock=lambda: clock[0]))
    e.start()
    return e, probe, clock, applied


def test_locked_session_pauses_and_restores_normal_settings(tmp_path):
    e, probe, clock, applied = _eng(tmp_path)
    e.set_mode("max")
    e.set_oc_level(2)
    e.set_fan_level(3)
    e.tick()
    assert e.oc.cur == 150 and e.fan.cur == 3 and e.applied == "max"
    probe.state = (True, True)                         # Win+L
    clock[0] += 1
    e.tick()
    snap = e.snapshot()
    assert snap["paused"] is True and e.oc.cur == 0 and e.fan.cur == 0
    assert e.applied is None and applied[-1] == e.profile_for("saver").overlay      # заблокирован: экономный
    assert any("экономный режим" in m or "power saver" in m for m in snap["log"])
    n = len(applied)
    e.set_oc_level(3)                                  # в заблокированной сессии ничего не применяем
    e.set_fan_level(1)
    e.set_mode("saver")
    e.set_mode("max")
    clock[0] += 5
    e.tick()
    assert e.oc.cur == 0 and e.fan.cur == 0 and len(applied) == n


def test_resume_after_grace_reapplies_own_settings(tmp_path):
    e, probe, clock, applied = _eng(tmp_path)
    e.set_mode("max")
    e.set_oc_level(2)
    e.set_fan_level(2)
    e.tick()
    probe.state = (False, False)                       # переключились на другого пользователя
    clock[0] += 1
    e.tick()
    assert e.paused and e.oc.cur == 0
    e.oc.cur, e.fan.cur = 999, 3                       # «другая копия» что-то поставила, пока мы были на паузе
    probe.state = (True, False)
    clock[0] += 1
    e.tick()                                           # вернулись: сначала выдержка, ничего не трогаем
    assert not e.paused and e.oc.cur == 999 and e.fan.cur == 3
    clock[0] += Engine.RESUME_GRACE_SEC + 0.1
    e.tick()
    assert e.applied == "max" and e.oc.cur == 150 and e.fan.cur == 2
    assert any("снова активна" in m or "active again" in m for m in e.snapshot()["log"])


def test_unknown_session_state_counts_as_active(tmp_path):
    e, probe, clock, _ = _eng(tmp_path)
    probe.state = None
    e.tick()
    assert not e.paused


def test_parse_loginctl():
    assert sessmod.parse_loginctl("Active=yes\nLockedHint=no\n") == (True, False)
    assert sessmod.parse_loginctl("Active=yes\nLockedHint=yes\n") == (True, True)
    assert sessmod.parse_loginctl("Active=no\nLockedHint=no\n") == (False, False)
    assert sessmod.parse_loginctl("") is None


def test_session_watch_caches_and_reason():
    calls = []
    t = [0.0]
    w = sessmod.SessionWatch(lambda: calls.append(1) or (True, True), interval=2.0, clock=lambda: t[0])
    assert w.active() is False and w.reason == "locked"
    t[0] = 1.0
    w.active()
    assert len(calls) == 1                             # чаще раза в 2 с не спрашиваем
    t[0] = 3.0
    w._probe = lambda: (False, False)
    assert w.active() is False and w.reason == "background"


def test_names_are_per_user(monkeypatch):
    """Канал «уже запущено» и задачи планировщика свои у каждого пользователя."""
    monkeypatch.setattr(sessmod.getpass, "getuser", lambda: "serik")
    assert sessmod.user_tag() == "serik"
    tags = {}
    for name in ("Мама", "Папа", "John Smith", "John_Smith"):
        monkeypatch.setattr(sessmod.getpass, "getuser", lambda n=name: n)
        tags[name] = sessmod.user_tag()
    assert len(set(tags.values())) == 4                # у всех разные, в том числе у кириллических имён
    assert tags["Мама"].startswith("u-") and tags["John_Smith"] == "John_Smith"
    assert all(len(t) <= 40 and all(c.isascii() for c in t) for t in tags.values())
    import main
    from gameboost import autostart
    from gameboost.ui import elevate
    assert main.SOCKET_NAME.startswith("PlayBoosted-") and main.SOCKET_NAME != "PlayBoosted-single-instance"
    assert autostart.TASK.startswith("PlayBoostedWatchdog-") and elevate.ADMIN_TASK.startswith("PlayBoostedAdmin-")


def test_admin_task_of_another_user_is_not_used(monkeypatch, tmp_path):
    from gameboost.ui import elevate
    import subprocess

    class R:
        def __init__(self, out):
            self.returncode, self.stdout = 0, out
    exe = str(tmp_path / "PlayBoosted.exe")
    monkeypatch.setattr(elevate.sys, "platform", "win32")
    monkeypatch.setattr(elevate, "_exe_and_args", lambda: (exe, []))
    monkeypatch.setattr(elevate, "protected", lambda: True)
    monkeypatch.setattr(elevate, "current_user_ids", lambda: {"serik", "desktop\\serik", "s-1-5-21-1-2-3-1001"})
    xml = ("<Principals><Principal id='Author'><UserId>{u}</UserId><LogonType>InteractiveToken</LogonType>"
           "</Principal></Principals><Exec><Command>{e}</Command><Arguments>--elevated</Arguments></Exec>")
    monkeypatch.setattr(subprocess, "run", lambda a, **k: R(xml.format(u="S-1-5-21-1-2-3-1001", e=exe)))
    assert elevate.admin_task_ok() is True
    monkeypatch.setattr(subprocess, "run", lambda a, **k: R(xml.format(u="DESKTOP\\mama", e=exe)))
    assert elevate.admin_task_ok() is False            # задача другого пользователя: запустила бы нас в его сессии


def test_session_zero_detected(monkeypatch):
    monkeypatch.setattr(sessmod.sys, "platform", "linux")
    assert sessmod.own_session_id() is None


def test_lock_is_quiet_other_user_is_default(tmp_path):
    """Заблокировал экран — экономный режим. Потом вошёл другой пользователь — обычные настройки Windows."""
    e, probe, clock, applied = _eng(tmp_path)
    e.set_mode("max")
    e.tick()
    probe.state = (True, True)                        # Win+L
    clock[0] += 1
    e.tick()
    assert applied[-1] == e.profile_for("saver").overlay
    n = len(applied)
    clock[0] += 5
    e.tick()
    assert len(applied) == n                           # пока заблокирован — ничего не дёргаем повторно
    probe.state = (False, False)                       # вошёл другой пользователь: наша сессия в фоне
    clock[0] += 1
    e.tick()
    assert applied[-1] == e.profile_for("default").overlay
    probe.state = (True, False)                        # вернулись
    clock[0] += 1
    e.tick()
    clock[0] += Engine.RESUME_GRACE_SEC + 0.1
    e.tick()
    assert e.applied == "max" and not e.paused


def test_other_user_directly_is_default(tmp_path):
    e, probe, clock, applied = _eng(tmp_path)
    e.tick()
    probe.state = (False, False)
    clock[0] += 1
    e.tick()
    assert e.paused and applied[-1] == e.profile_for("default").overlay

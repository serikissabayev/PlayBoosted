"""Кулер: обнаружение, применение уровней, предохранитель по температуре, возврат в Авто, помощник, крутилка."""
from __future__ import annotations

import os

import pytest

from gameboost import fan as fanmod
from gameboost.config import Store
from gameboost.engine import Engine
from tests.test_ui_smoke import ui  # noqa: F401  (общая заготовка окна)


def _hw(root, idx, name, pwms=(1,), enable="2", pwm="120", fans=(2400,)):
    d = root / f"hwmon{idx}"
    d.mkdir(parents=True)
    (d / "name").write_text(name + "\n")
    for n in pwms:
        (d / f"pwm{n}").write_text(pwm + "\n")
        (d / f"pwm{n}_enable").write_text(enable + "\n")
    for i, r in enumerate(fans, start=1):
        (d / f"fan{i}_input").write_text(f"{r}\n")
    return d


def _rd(p):
    return p.read_text().strip()


def test_detect_nothing(tmp_path):
    (tmp_path / "hw").mkdir()
    b, hint = fanmod.detect(str(tmp_path / "hw"), str(tmp_path / "nope"), nvml=False)
    assert b is None and hint == ""
    c = fanmod.FanControl(b, hint)
    assert not c.available and c.apply(fanmod.MAX) == fanmod.UNSUPPORTED and c.rpm() == []


def test_generic_hwmon_levels_and_restore(tmp_path):
    hw = tmp_path / "hw"
    d = _hw(hw, 0, "dell_smm", pwms=(1, 2), enable="2")
    _hw(hw, 1, "coretemp", pwms=())                     # датчики без ШИМ пропускаем
    st = tmp_path / "fan.json"
    b, _ = fanmod.detect(str(hw), str(tmp_path / "nope"), nvml=False, state_file=str(st))
    assert isinstance(b, fanmod.HwmonPwm) and len(b.channels) == 2 and b.name == "dell_smm"
    assert b.matches(fanmod.AUTO) is True and b.matches(fanmod.LOW) is False
    assert b.apply(fanmod.LOW) == fanmod.OK
    assert _rd(d / "pwm1_enable") == "1" and _rd(d / "pwm1") == str(round(35 * 255 / 100))
    assert b.matches(fanmod.LOW) is True
    assert b.apply(fanmod.MAX) == fanmod.OK and _rd(d / "pwm2") == "255"
    assert b.apply(fanmod.AUTO) == fanmod.OK
    assert _rd(d / "pwm1_enable") == "2" and _rd(d / "pwm2_enable") == "2"   # вернули исходный режим
    assert b.rpm() == [2400]


def test_generic_hwmon_restores_original_mode(tmp_path):
    hw = tmp_path / "hw"
    d = _hw(hw, 0, "nct6775", enable="5")               # у некоторых плат «авто» = 5 (SmartFan)
    b, _ = fanmod.detect(str(hw), str(tmp_path / "nope"), nvml=False, state_file=str(tmp_path / "s.json"))
    b.apply(fanmod.MEDIUM)
    assert _rd(d / "pwm1_enable") == "1" and _rd(d / "pwm1") == str(round(60 * 255 / 100))
    b.apply(fanmod.AUTO)
    assert _rd(d / "pwm1_enable") == "5"


def test_hp_only_auto_and_max(tmp_path):
    hw = tmp_path / "hw"
    d = _hw(hw, 0, "hp", enable="2", fans=())
    b, _ = fanmod.detect(str(hw), str(tmp_path / "nope"), nvml=False)
    assert isinstance(b, fanmod.HpFan) and b.levels == (fanmod.AUTO, fanmod.MAX)
    assert b.apply(fanmod.MAX) == fanmod.OK and _rd(d / "pwm1_enable") == "0" and b.matches(fanmod.MAX)
    assert b.apply(fanmod.LOW) == fanmod.UNSUPPORTED
    assert b.apply(fanmod.AUTO) == fanmod.OK and _rd(d / "pwm1_enable") == "2"
    assert fanmod.FanControl(b).apply(fanmod.MEDIUM) == fanmod.UNSUPPORTED


def test_thinkpad(tmp_path):
    proc = tmp_path / "fan"
    proc.write_text("status:\t\tenabled\nspeed:\t\t3100\nlevel:\t\tauto\n"
                    "commands:\tlevel <level> (<level> is 0-7, auto, disengaged, full-speed)\n")
    b, _ = fanmod.detect(str(tmp_path / "nohw"), str(proc), nvml=False)
    assert isinstance(b, fanmod.ThinkpadFan) and b.rpm() == [3100] and b.matches(fanmod.AUTO)
    assert b.apply(fanmod.MAX) == fanmod.OK and _rd(proc) == "level full-speed"
    proc.write_text("status:\t\tenabled\nspeed:\t\t3100\nlevel:\t\tauto\n")       # без fan_control=1
    b, hint = fanmod.detect(str(tmp_path / "nohw"), str(proc), nvml=False)
    assert b is None and hint == "thinkpad"


def test_non_root_without_helper_asks_admin(tmp_path, monkeypatch):
    hw = tmp_path / "hw"
    _hw(hw, 0, "asus", enable="2")
    b, _ = fanmod.detect(str(hw), str(tmp_path / "nope"), nvml=False)
    monkeypatch.setattr(fanmod.sys, "platform", "linux")
    monkeypatch.setattr(fanmod.os, "geteuid", lambda: 1000, raising=False)
    assert fanmod.FanControl(b).apply(fanmod.MAX) == fanmod.NO_ADMIN


# ------------------------------------------------------------------ движок
class FakeFan:
    available, name, hint = True, "Fake fan", ""
    levels = (0, 1, 2, 3)

    def __init__(self, code="ok"):
        self.code, self.calls, self.cur, self.firmware_override = code, [], 0, False

    def apply(self, level):
        self.calls.append(level)
        if self.code == "ok":
            self.cur = level
        return self.code

    def drifted(self, level):
        return self.cur != level

    def rpm(self):
        return [1000 + 1000 * self.cur]


def _eng(tmp_path, fan, temps=(50, 60), t=None):
    from gameboost.gpu import FakeGpuMonitor
    from gameboost.power import DryRunPower
    clock = t or [1000.0]
    store = Store(tmp_path / "cfg")
    temp = {"v": temps}
    e = Engine(store, DryRunPower(), FakeGpuMonitor(), lister=lambda: [], clock=lambda: clock[0],
               state_file=tmp_path / "st.json", fan=fan, temps=lambda: temp["v"])
    e.start()
    return e, temp, clock


def test_engine_fan_levels_any_mode_and_auto_on_exit(tmp_path):
    f = FakeFan()
    e, _, _ = _eng(tmp_path, f)
    assert e.store.settings.mode != "max"
    e.set_fan_level(3)                                  # кулер работает в любом режиме
    snap = e.snapshot()["fan"]
    assert f.cur == 3 and snap["applied"] == 3 and snap["level"] == 3 and snap["rpm"] == [4000]
    assert e.store.settings.fan_dirty is True and e.store.settings.fan_level == 3
    e.set_fan_level(0)
    assert f.cur == 0 and e.store.settings.fan_dirty is False
    e.set_fan_level(1)
    e.shutdown()                                        # закрытие программы: обратно в Авто
    assert f.cur == 0 and e.store.settings.fan_dirty is False


def test_engine_fan_fuse_returns_auto_when_hot(tmp_path):
    f = FakeFan()
    e, temp, _ = _eng(tmp_path, f)
    e.set_fan_level(1)
    assert f.cur == 1
    temp["v"] = (fanmod.SAFE_GPU_C, 60)
    e.tick()
    snap = e.snapshot()["fan"]
    assert f.cur == 0 and snap["level"] == 0 and snap["note"] == "hot"
    assert any("нагрелся" in m or "reached" in m for m in e.snapshot()["log"])
    e.set_fan_level(3)                                  # «Максимум» в жару можно: он только охлаждает
    e.tick()
    assert f.cur == 3 and e.snapshot()["fan"]["note"] == ""
    temp["v"] = (50, fanmod.SAFE_CPU_C)
    e.set_fan_level(2)
    assert f.cur == 0 and e.snapshot()["fan"]["level"] == 0   # горячий процессор: «Средний» не даём


def test_engine_fan_restored_after_crash(tmp_path):
    f = FakeFan()
    e, _, _ = _eng(tmp_path, f)
    e.set_fan_level(1)
    del e                                               # «падение» без shutdown, метка на диске осталась
    f2 = FakeFan()
    f2.cur = 1
    store = Store(tmp_path / "cfg")
    store.settings.fan_level = 0                        # пользователь в прошлый раз уже вернул бы «Авто» — проверим чистый случай
    store.save()
    e2, _, _ = _eng(tmp_path, f2)
    e2.tick()
    assert f2.calls[0] == 0 and f2.cur == 0 and e2.store.settings.fan_dirty is False


def test_engine_fan_reapplies_when_firmware_overrides(tmp_path):
    f = FakeFan()
    e, _, clock = _eng(tmp_path, f)
    e.set_fan_level(2)
    n = len(f.calls)
    f.cur = 0                                           # прошивка ноутбука перебила обороты
    clock[0] += 11
    e.tick()
    assert f.cur == 2 and len(f.calls) == n + 1


def test_engine_fan_errors_and_retry(tmp_path):
    f = FakeFan("admin")
    e, _, clock = _eng(tmp_path, f)
    e.set_fan_level(3)
    snap = e.snapshot()["fan"]
    assert snap["error"] == "admin" and snap["applied"] == 0 and e.store.settings.fan_dirty is False
    n = len(f.calls)
    e.tick()
    assert len(f.calls) == n                            # не долбим каждую секунду
    f.code = "ok"
    clock[0] += 31
    e.tick()
    assert f.cur == 3 and e.snapshot()["fan"]["error"] == ""


def test_engine_without_fan_control(tmp_path):
    e, _, _ = _eng(tmp_path, fanmod.FanControl(None, "thinkpad"))
    e.set_fan_level(3)
    s = e.snapshot()["fan"]
    assert s["available"] is False and s["hint"] == "thinkpad" and s["applied"] == 0


# ------------------------------------------------------------------ помощник
def test_helper_fan_command(tmp_path, monkeypatch):
    from gameboost import roothelper
    hw = tmp_path / "hw"
    d = _hw(hw, 0, "asus", enable="2")
    real = fanmod.detect
    monkeypatch.setattr(fanmod, "detect", lambda: real(str(hw), str(tmp_path / "nope"), nvml=False,
                                                     state_file=str(tmp_path / "s.json")))
    monkeypatch.setattr(roothelper.os, "geteuid", lambda: 0, raising=False)
    assert roothelper.main(["fan", "3"]) == 0 and _rd(d / "pwm1") == "255"
    assert roothelper.main(["fan", "0"]) == 0 and _rd(d / "pwm1_enable") == "2"
    for bad in (["fan", "4"], ["fan", "-1"], ["fan"], ["fan", "99999"]):
        assert roothelper.main(bad) == 2
    monkeypatch.setattr(roothelper, "call", lambda *a: (126, ""))
    assert roothelper.fan(3) == "admin"
    monkeypatch.setattr(roothelper, "call", lambda *a: (0, "ok"))
    assert roothelper.fan(3) == "ok"


def test_fancontrol_routes_through_helper(monkeypatch):
    from gameboost import roothelper
    sent = []
    monkeypatch.setattr(roothelper, "fan", lambda lv: sent.append(lv) or "ok")
    c = fanmod.FanControl(fanmod.HwmonPwm([("/x", 1)], ["asus"]), via_helper=True)
    assert c.apply(2) == "ok" and sent == [2]


# ------------------------------------------------------------------ интерфейс
def test_fan_knob_ui(ui):
    app, win, ctl, procs, eng = ui
    f = FakeFan()
    eng.fan = f
    win.refresh()
    h = win.home
    assert h.fan_knob.is_active() and h.fan_knob.zero_text == "AUTO" and h.fan_knob.max_level == 3
    h.fan_knob.level_requested.emit(3)                  # без подтверждений
    win.refresh()
    assert f.cur == 3 and "100%" in h.fan_caption.text()
    h.fan_knob.level_requested.emit(0)
    win.refresh()
    assert f.cur == 0 and h.fan_caption.text().startswith(("Кулер: Авто", "Fan: Auto"))
    hp = FakeFan()
    hp.levels = (0, 3)
    eng.fan = hp
    win.refresh()
    assert h.fan_knob.disabled_levels == {1, 2}
    eng.fan = fanmod.FanControl(None, "")
    win.refresh()
    assert not h.fan_knob.is_active()
    shown = []
    h.notice.connect(shown.append)
    h.fan_knob.locked_clicked.emit()
    assert shown and ("кулер" in shown[0].lower() or "fan" in shown[0].lower())
    eng.fan = fanmod.FanControl(None)


def test_knob_skips_disabled_levels():
    from PySide6.QtCore import QPoint, QPointF
    from PySide6.QtGui import QWheelEvent
    from PySide6.QtCore import Qt
    from gameboost.ui.knob import FAN_ANGLES, FAN_COLORS, OcKnob
    k = OcKnob(FAN_ANGLES, FAN_COLORS, zero_text="AUTO", confirm_last=False)
    k.disabled_levels = {1, 2}
    got = []
    k.level_requested.connect(got.append)
    ev = QWheelEvent(QPointF(40, 40), QPointF(40, 40), QPoint(0, 0), QPoint(0, 120), Qt.MouseButton.NoButton,
                     Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
    k.wheelEvent(ev)
    assert got == [3]                                   # колесо перепрыгивает недоступные положения


# ------------------------------------------------------------------ ThinkPad: включение одним нажатием
_TP_LOCKED = "status:\t\tenabled\nspeed:\t\t3100\nlevel:\t\tauto\n"
_TP_OPEN = _TP_LOCKED + "commands:\tlevel <level> (<level> is 0-7, auto, disengaged, full-speed)\n"


def test_enable_thinkpad_reload_works(tmp_path):
    proc, conf = tmp_path / "fan", tmp_path / "tp.conf"
    proc.write_text(_TP_LOCKED)
    cmds = []

    def run(cmd):
        cmds.append(cmd)
        if cmd == ["modprobe", "thinkpad_acpi"]:
            proc.write_text(_TP_OPEN)                   # модуль перезагружен с fan_control=1
        return 0
    assert fanmod.enable_thinkpad(str(conf), str(proc), run) == "ok"
    assert conf.read_text() == "options thinkpad_acpi fan_control=1\n"
    assert cmds == [["modprobe", "-r", "thinkpad_acpi"], ["modprobe", "thinkpad_acpi"]]
    b, _ = fanmod.detect(str(tmp_path / "nohw"), str(proc), nvml=False)
    assert isinstance(b, fanmod.ThinkpadFan)


def test_enable_thinkpad_needs_reboot_when_module_busy(tmp_path):
    proc, conf = tmp_path / "fan", tmp_path / "tp.conf"
    proc.write_text(_TP_LOCKED)
    cmds = []
    assert fanmod.enable_thinkpad(str(conf), str(proc), lambda c: cmds.append(c) or 1) == "reboot"
    assert cmds == [["modprobe", "-r", "thinkpad_acpi"]] and conf.exists()   # модуль занят: второй modprobe не трогаем


def test_enable_thinkpad_already_on(tmp_path):
    proc, conf = tmp_path / "fan", tmp_path / "tp.conf"
    proc.write_text(_TP_OPEN)
    assert fanmod.enable_thinkpad(str(conf), str(proc), lambda c: 1 / 0) == "ok" and not conf.exists()


def test_reboot_hint_when_conf_written(tmp_path, monkeypatch):
    proc, conf = tmp_path / "fan", tmp_path / "tp.conf"
    proc.write_text(_TP_LOCKED)
    monkeypatch.setattr(fanmod, "THINKPAD_CONF", str(conf))
    assert fanmod.detect(str(tmp_path / "nohw"), str(proc), nvml=False)[1] == "thinkpad"
    conf.write_text("x")
    assert fanmod.detect(str(tmp_path / "nohw"), str(proc), nvml=False)[1] == "thinkpad_reboot"


def test_helper_fan_enable(monkeypatch):
    from gameboost import roothelper
    monkeypatch.setattr(roothelper, "call", lambda *a, **k: (0, "reboot"))
    assert roothelper.fan_enable() == "reboot"
    monkeypatch.setattr(roothelper, "call", lambda *a, **k: (126, ""))
    assert roothelper.fan_enable() == "admin"
    monkeypatch.setattr(roothelper.os, "geteuid", lambda: 0, raising=False)
    assert roothelper.main(["fan-enable", "2"]) == 2


def test_click_grey_fan_knob_on_thinkpad_enables(ui, monkeypatch):
    """Серая ручка FAN на ThinkPad: одно нажатие включает управление, без терминала и без диалогов."""
    app, win, ctl, procs, eng = ui
    from gameboost import roothelper
    eng.fan = fanmod.FanControl(None, "thinkpad")
    win.refresh()
    h = win.home
    assert not h.fan_knob.is_active() and "нажмите" in h.fan_caption.text().lower()
    monkeypatch.setattr(roothelper, "available", lambda: True)
    calls = []
    monkeypatch.setattr(roothelper, "fan_enable", lambda: calls.append(1) or "ok")
    monkeypatch.setattr(fanmod, "create", lambda: FakeFan())
    toasts = []
    monkeypatch.setattr(win, "toast", toasts.append)
    h.fan_knob.locked_clicked.emit()
    import time
    for _ in range(50):
        app.processEvents()
        if not getattr(win, "_fan_enabling", False):
            break
        time.sleep(0.05)
    app.processEvents()
    assert calls == [1] and eng.fan.available and h.fan_knob.is_active()
    assert any("Готово" in t or "Done" in t for t in toasts)
    eng.fan = fanmod.FanControl(None)

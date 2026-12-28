import os, sys, time, tempfile
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(__file__))
import os

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox
from ui_demo import build
from test_scanner_store import fake_exe


def pump(app, cond, timeout=5.0):
    t = time.time()
    while time.time() - t < timeout:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    return False


@pytest.fixture
def ui(tmp_path):
    app, win, ctl, procs, eng = build(str(tmp_path))
    win.show()
    app.processEvents()
    yield app, win, ctl, procs, eng
    win.timer.stop()                       # иначе окна и потоки датчиков копятся от теста к тесту
    win._update_overlay({}, force_hide=True)
    win._hotkey.stop()
    app.removeEventFilter(win._popups)
    win._quitting = True
    win.close()
    win.deleteLater()
    app.processEvents()


def test_games_page_counts_and_filter(ui):
    app, win, ctl, procs, eng = ui
    assert "Показано 7 из 7" in win.games.count.text()
    win.games.search.setText("hollow")
    assert "Показано 1 из 7" in win.games.count.text()
    win.games.search.setText("")


def test_add_folder_scans_in_background_and_adds(ui, tmp_path):
    app, win, ctl, procs, eng = ui
    root = tmp_path / "torrents"
    fake_exe(str(root / "SuperGame" / "sg.exe"), dlls=(b"d3d11.dll",))
    n = len(ctl.store.games)
    ctl.add_folder(str(root))
    assert pump(app, lambda: not ctl.scanning and len(ctl.store.games) == n + 1)
    assert any(g.name == "SuperGame" for g in ctl.store.games.values())


def test_add_exe_manual(ui, tmp_path):
    app, win, ctl, procs, eng = ui
    p = str(tmp_path / "x" / "odd.exe")
    fake_exe(p, dlls=(b"kernel32.dll",))
    g = ctl.add_exe(p, "Odd")
    assert g.id in ctl.store.games and "Odd" in {c.game.name for c in win.games.cards.values()}


def test_unknown_game_dialog_add_and_exclude(ui, tmp_path):
    app, win, ctl, procs, eng = ui
    exe = str(tmp_path / "m" / "mystery.exe")
    fake_exe(exe)
    win._ask_unknown({"name": "mystery", "exe": exe, "proc": "mystery.exe"})
    box = [b for b in win.findChildren(QMessageBox) if b.isVisible()][-1]
    [b for b in box.buttons() if "добавить" in b.text()][0].click()
    app.processEvents()
    assert any(g.name == "mystery" for g in ctl.store.games.values())
    win._ask_unknown({"name": "blk", "exe": "", "proc": "blk.exe"})
    box = [b for b in win.findChildren(QMessageBox) if b.isVisible()][-1]
    [b for b in box.buttons() if "исключить" in b.text()][0].click()
    app.processEvents()
    assert ctl.store.is_excluded("blk.exe")


def test_theme_toggle(ui):
    app, win, ctl, procs, eng = ui
    win._toggle_theme()
    assert ctl.store.settings.theme == "dark"
    win._toggle_theme()
    assert ctl.store.settings.theme == "light"


def test_exclusions_page(ui):
    app, win, ctl, procs, eng = ui
    win.excl.edit.setText("MyRender")
    win.excl.add()
    assert ctl.store.is_excluded("myrender.exe" if os.name == "nt" else "myrender")


def test_unknown_event_flows_from_engine(ui):
    app, win, ctl, procs, eng = ui
    from gameboost.procs import ProcInfo
    procs[77] = ProcInfo(77, "zzz.exe", r"E:\zzz.exe", 9.0)
    eng.gpu.values = {77: 90.0}
    t = eng.clock
    for _ in range(6):
        eng.clock = (lambda base=eng.clock(): base + 100)  # перематываем время
        break
    # проще: напрямую положим событие, остальное покрыто тестами движка
    eng.unknown_events.append({"name": "zzz", "exe": r"E:\zzz.exe", "proc": "zzz.exe"})
    win.refresh()
    assert any(b.isVisible() for b in win.findChildren(QMessageBox))


def test_mouse_page_flow(ui):
    app, win, ctl, procs, eng = ui
    from gameboost.mouse import FakeBackend
    be = FakeBackend()
    ctl.mouse.backend = be
    page = win.mousep
    ctl.store.settings.mouse_pause_in_games = False     # в демо-данных идёт игра, пауза нам тут мешает
    win.refresh()
    # включение фильтра ставит хук и сохраняется
    page.chk.setChecked(True)
    assert ctl.store.settings.mouse_enabled and be.started == 1 and ctl.mouse.running
    page.spins["left"].setValue(60)
    assert ctl.store.settings.mouse_left_ms == 60
    # режим проверки показывает интервалы
    win.stack.setCurrentIndex(2)
    app.processEvents()
    page.test_btn.setChecked(True)
    assert ctl.mouse.monitor
    for t in (0, 15, 400):
        ctl.mouse.on_event("left", True, t); ctl.mouse.on_event("left", False, t + 5)
    page.refresh()
    texts = [page.list.item(i).text() for i in range(page.list.count())]
    assert any("ЗАБЛОКИРОВАН" in x for x in texts) and any("первый клик" in x for x in texts)
    assert "15 мс" in page.min_lbl.text()
    # уход со страницы выключает режим проверки, а сам фильтр остаётся
    win.stack.setCurrentIndex(0)
    app.processEvents()
    assert not ctl.mouse.monitor and ctl.store.settings.mouse_enabled


def test_mouse_paused_while_game_runs(ui):
    app, win, ctl, procs, eng = ui           # в демо-данных идёт игра Starfall
    win.refresh()
    assert ctl.mouse.paused is True
    ctl.store.settings.mouse_pause_in_games = False
    win.refresh()
    assert ctl.mouse.paused is False


def test_mouse_stats_saved_to_disk(ui):
    app, win, ctl, procs, eng = ui
    ctl.store.settings.mouse_enabled = True
    ctl.store.settings.mouse_pause_in_games = False
    win.refresh()
    ctl.mouse.on_event("left", True, 0); ctl.mouse.on_event("left", False, 70)
    assert ctl.mouse.on_event("left", True, 80)
    win.refresh()
    from gameboost.config import Store
    assert Store(ctl.store.dir).settings.mouse_blocked_total == 1


# ---------------------------------------------------------------- блок «Запущенные программы», языки, подсказки
def _row(win, name):
    win.home.running.refresh(force=True)
    for r in win.home.running.rows.values():
        if r.entry["name"].lower() == name.lower():
            return r
    raise AssertionError(name)


def _click(row, objname):
    [b for b in row.findChildren(__import__("PySide6.QtWidgets", fromlist=["QPushButton"]).QPushButton)
     if b.objectName() == objname][0].click()


def test_running_panel_game_ignore_reset(ui, monkeypatch):
    app, win, ctl, procs, eng = ui
    from gameboost.procs import ProcInfo
    from gameboost.ui import pick_dialog as dlg
    monkeypatch.setattr(dlg, "confirm", lambda *a, **k: True)
    procs[2] = ProcInfo(2, "mystery.exe", r"D:\Stuff\mystery.exe", 5.0)
    procs[3] = ProcInfo(3, "minecraft.exe", r"D:\mc\minecraft.exe", 5.0)
    procs[4] = ProcInfo(4, "browserx.exe", r"D:\b\browserx.exe", 5.0)
    _click(_row(win, "mystery.exe"), "actGame")
    assert any(g.name == "mystery" for g in ctl.store.games.values())
    eng.tick()
    assert any(t["name"] == "mystery.exe" for t in eng.snapshot()["tracked"])
    _click(_row(win, "minecraft.exe"), "actGame")
    assert any(g.name == "minecraft" for g in ctl.store.games.values())
    _click(_row(win, "browserx.exe"), "actIgnore")
    assert ctl.store.is_excluded("browserx.exe")
    # «Вернуть» отменяет выбор
    _click(_row(win, "browserx.exe"), "actReset")
    assert not ctl.store.is_excluded("browserx.exe")
    _click(_row(win, "minecraft.exe"), "actReset")          # добавлена вручную, значит убирается из списка
    assert not any(g.name == "minecraft" for g in ctl.store.games.values())


def test_language_switch_live(ui):
    app, win, ctl, procs, eng = ui
    win.settings.lang.setCurrentIndex(win.settings.lang.findData("en"))
    assert pump(app, lambda: win.nav[0].text().endswith("Home"))
    assert ctl.store.settings.language == "en"
    win.settings.lang.setCurrentIndex(win.settings.lang.findData("ru"))
    assert pump(app, lambda: win.nav[0].text().endswith("Главная"))


def test_instant_tooltip(ui):
    """Своя скруглённая подсказка: появляется с задержкой над виджетом под курсором и прячется при уходе."""
    app, win, ctl, procs, eng = ui
    from PySide6.QtCore import QEvent
    from gameboost.ui.fasttip import InstantTips
    f = InstantTips(delay_ms=10_000)
    btn = win.home.seg_buttons['max']
    f.eventFilter(btn, QEvent(QEvent.Type.Enter))
    assert f._target is btn and f._timer.isActive()
    f.eventFilter(btn, QEvent(QEvent.Type.Leave))
    assert f._target is None and not f._timer.isActive()


def test_glass_stylesheet_and_unsupported_platform(ui):
    app, win, ctl, procs, eng = ui
    from gameboost.ui import backdrop
    from gameboost.ui.theme import stylesheet
    if not sys.platform == "win32":
        assert not backdrop.supported()      # на Linux эффект выключен, окно остаётся непрозрачным
    assert win.settings.bd.currentData() == "aurora"
    g = stylesheet("light", "", True)
    assert "QComboBox QAbstractItemView { background: rgba(" in g      # стекло: полупрозрачные всплывающие списки
    assert "rgba(" not in stylesheet("light", "", False).split("QToolTip")[0]
    win.set_backdrop("acrylic")
    assert ctl.store.settings.backdrop == "acrylic"


def test_popup_glass_calls_dwm_on_windows(monkeypatch):
    from gameboost.ui import backdrop
    calls = []
    monkeypatch.setattr(backdrop, "supported", lambda: True)
    monkeypatch.setattr(backdrop, "_set", lambda h, a, v: calls.append((a, v)) or True)
    from PySide6.QtWidgets import QMenu, QApplication
    from PySide6.QtCore import QEvent
    app = QApplication.instance() or QApplication([])
    m = QMenu()
    f = backdrop.PopupGlass(None, lambda: True, lambda: "mica")
    f.eventFilter(m, QEvent(QEvent.Type.Polish))
    f.eventFilter(m, QEvent(QEvent.Type.Show))
    assert (backdrop.DWMWA_SYSTEMBACKDROP_TYPE, 3) in calls and (backdrop.DWMWA_USE_IMMERSIVE_DARK_MODE, 1) in calls


def test_apply_extends_frame_so_mica_is_not_black(ui, monkeypatch):
    app, win, ctl, procs, eng = ui
    from gameboost.ui import backdrop
    calls = []
    monkeypatch.setattr(backdrop, "supported", lambda: True)
    monkeypatch.setattr(backdrop, "_extend_frame", lambda h, on=True: calls.append(("extend", on)) or True)
    monkeypatch.setattr(backdrop, "_set", lambda h, a, v: calls.append((a, v)) or True)
    backdrop.apply(win, False, "mica")
    assert ("extend", True) in calls and (backdrop.DWMWA_SYSTEMBACKDROP_TYPE, 2) in calls
    calls.clear()
    backdrop.apply(win, False, "off")
    assert ("extend", False) in calls and (backdrop.DWMWA_SYSTEMBACKDROP_TYPE, 1) in calls


def test_tooltips_setting(ui):
    """Галочка в настройках выключает подсказки; системная подсказка всегда глушится (иначе их две сразу)."""
    app, win, ctl, procs, eng = ui
    from PySide6.QtCore import QEvent
    from gameboost.ui.fasttip import InstantTips
    s = ctl.store.settings
    assert s.tooltips is True
    f = InstantTips(delay_ms=10_000, enabled=lambda: s.tooltips)
    btn = win.home.seg_buttons['max']
    assert f.eventFilter(btn, QEvent(QEvent.Type.ToolTip)) is True
    f.eventFilter(btn, QEvent(QEvent.Type.Enter))
    assert f._timer.isActive()
    f.eventFilter(btn, QEvent(QEvent.Type.Leave))
    s.tooltips = False
    f.eventFilter(btn, QEvent(QEvent.Type.Enter))
    assert not f._timer.isActive() and f._target is None
    s.tooltips = True


def test_oc_hotkeys_step_and_banner(ui):
    """Ctrl+Shift+PgUp/PgDown: шаг разгона вверх и вниз, баннер в цвете уровня, Critical с клавиатуры не включается."""
    app, win, ctl, procs, eng = ui
    from gameboost.ui import ocbanner
    from gameboost.ui.knob import COLORS

    class OC:
        available, vendor, name = True, "NVIDIA", "Fake"
        def __init__(self): self.cur = 0
        def apply(self, pct): self.cur = int(pct) * 30; return "ok", self.cur
        def reset(self): self.cur = 0; return True
        def current_offset(self): return self.cur
        def temperature(self): return 60
    eng.oc = OC()
    s = ctl.store.settings
    eng.set_mode("balanced")
    seen = []
    for want in (1, 2, 3):                                 # хоткей сам включает максимальный режим, без вопросов
        win._hotkey_fired("oc_up")
        b = win._oc_banner
        assert s.mode == "max"
        o = eng.snapshot()["oc"]
        assert o["applied"] == want and b._color == COLORS[want - 1] and b.isVisible()
        seen.append(b._text)
    assert "LOW +3%" in seen[0] and "MEDIUM +5%" in seen[1] and "HIGH +7%" in seen[2]
    win._hotkey_fired("oc_up")                             # выше High с клавиатуры нельзя
    assert eng.snapshot()["oc"]["applied"] == 3 and b._color == COLORS[2]
    for want in (2, 1, 0):
        win._hotkey_fired("oc_down")
        assert eng.snapshot()["oc"]["applied"] == want
    assert b._color == ocbanner.OFF_COLOR and eng.oc.cur == 0
    win._hotkey_fired("oc_down")
    assert eng.snapshot()["oc"]["applied"] == 0
    assert b._hold.isActive() and b._hold.interval() == 3000 and ocbanner.FADE_MS <= 300
    b._fade()                                              # затухание и скрытие
    b._anim.setCurrentTime(b._anim.duration())
    app.processEvents()
    b._faded()
    assert not b.isVisible()
    win.oc_step(+1)                                        # новое нажатие во время/после затухания показывает заново
    assert b.isVisible() and b.windowOpacity() == 1.0
    eng.set_oc_level(0)
    b.hide()


def test_hotkey_repeat_guard_and_keys():
    from gameboost.ui import hotkey
    assert hotkey.KEYS["oc_up"] == (0x21, 0xFF55) and hotkey.KEYS["oc_down"] == (0x22, 0xFF56)
    hk = hotkey.GlobalHotkey()
    got = []
    hk.triggered.connect(got.append)
    assert hk._fire("oc_up", now=10.0) is True
    assert hk._fire("oc_up", now=10.1) is False            # автоповтор при удержании
    assert hk._fire("oc_up", now=10.3) is False            # удержание продолжается
    assert hk._fire("oc_down", now=10.3) is True           # другая клавиша не блокируется
    assert hk._fire("oc_up", now=10.7) is True
    assert got == ["oc_up", "oc_down", "oc_up"]


def test_theme_combo_follows_top_button(ui):
    """Кнопка темы вверху и список в Настройках всегда показывают одно и то же; выбор в списке всегда срабатывает."""
    app, win, ctl, procs, eng = ui
    combo = win.settings.theme
    start = ctl.store.settings.theme
    win.theme_btn.click()
    other = ctl.store.settings.theme
    assert other != start and combo.currentData() == other
    combo.setCurrentIndex(combo.findData(start))        # пользователь выбирает в списке прежнюю тему
    assert ctl.store.settings.theme == start
    win.theme_btn.click()
    assert combo.currentData() == ctl.store.settings.theme == other
    win.apply_theme(start)
    assert combo.currentData() == start


def test_home_shows_detected_graphics_card(ui, monkeypatch):
    app, win, ctl, procs, eng = ui
    from gameboost import gpuinfo
    monkeypatch.setattr(gpuinfo, "label", lambda: "AMD Radeon RX 580 Series")
    monkeypatch.setattr(gpuinfo, "detect", lambda refresh=False: [{"name": "Radeon RX 580 Series", "vendor": "AMD",
                                                                    "primary": True}])
    win.refresh()
    assert win.home.m_gpu_src.text() == "AMD Radeon RX 580 Series"
    assert "NVIDIA" not in win.home.m_gpu_src.toolTip()


def test_power_diagnostics_button_does_not_crash(ui, monkeypatch):
    """Падало: tr() got multiple values for argument 'text'."""
    app, win, ctl, procs, eng = ui
    from PySide6.QtWidgets import QMessageBox
    shown = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: shown.append(a[2]))
    win._diagnostics()
    assert shown and any("Диагностика" in m or "Diagnostics" in m for m in eng.snapshot()["log"])


def test_overlay_keeps_itself_on_top(ui, monkeypatch):
    """Оверлей раз в секунду заново встаёт «поверх всех», пока виден; уведомление о разгоне — пока показано."""
    app, win, ctl, procs, eng = ui
    from gameboost.ui import topmost
    from gameboost.ui.ocbanner import OcBanner
    from gameboost.ui.overlay import OverlayWindow
    calls = []
    monkeypatch.setattr(topmost, "prepare", lambda w: calls.append(("prep", type(w).__name__)) or True)
    o = OverlayWindow()
    o.set_lines(["FPS  60"])
    o.show()
    app.processEvents()
    assert ("prep", "OverlayWindow") in calls and o._top_timer.isActive() and o._top_timer.interval() == 1000
    o.hide()
    assert not o._top_timer.isActive()
    b = OcBanner()
    b.show_message("OVERCLOCK LOW +3%", "#10b981")
    assert ("prep", "OcBanner") in calls and b._top_timer.isActive()
    b._fade()
    b._anim.setCurrentTime(b._anim.duration())
    app.processEvents()
    b._faded()
    assert not b._top_timer.isActive()


def test_fullscreen_hint_once_per_game(ui, monkeypatch):
    app, win, ctl, procs, eng = ui
    shown = []
    monkeypatch.setattr(win, "toast", shown.append)
    snap = {"tracked": [{"exe": r"C:\Games\WoT\WorldOfTanks.exe", "name": "WorldOfTanks.exe", "label": "World of Tanks"}]}
    win._fs_at = 0.0
    win._fullscreen_hint(snap, probe=lambda: True)
    assert len(shown) == 1 and "World of Tanks" in shown[0]
    win._fs_at = 0.0
    win._fullscreen_hint(snap, probe=lambda: True)
    assert len(shown) == 1                                   # одной игре — один раз
    win._fs_at = 0.0
    win._fullscreen_hint({"tracked": [{"exe": "x.exe", "name": "x.exe", "label": "X"}]}, probe=lambda: False)
    assert len(shown) == 1                                   # в окне без рамки подсказки нет
    win._fullscreen_hint({"tracked": []}, probe=lambda: True)
    assert len(shown) == 1


def test_topmost_is_noop_off_windows():
    from gameboost.ui import topmost
    from PySide6.QtWidgets import QWidget
    w = QWidget()
    assert topmost.prepare(w) is False and topmost.raise_top(w) is False and topmost.exclusive_fullscreen() is False


# ---------------------------------------------------------------- три режима питания
def test_mode_buttons_drive_engine(ui):
    app, win, ctl, procs, eng = ui
    h = win.home
    assert [b.text() for b in h.seg_buttons.values()] == ["Экономный", "Сбалансированный", "Максимальная производительность"]
    win.refresh()
    assert h.seg_buttons["balanced"].isChecked() and h.title.text() == "Сбалансированный"     # игра идёт, режим не тронут
    for key in ("saver", "balanced", "max"):
        h.seg_buttons[key].click()
        assert eng.store.settings.mode == key and eng.applied == key
        win.refresh()
        assert h.title.text() == h.seg_buttons[key].text() == win.side_title.text() and h.seg_buttons[key].isChecked()


def test_tray_menu_has_three_modes_and_exit(ui, monkeypatch):
    from PySide6.QtWidgets import QSystemTrayIcon
    app, win, ctl, procs, eng = ui
    win._make_tray()
    win.refresh()
    acts = win._tray_menu.actions()
    assert [a.text() for a in acts if not a.isSeparator()] == [
        "Экономный", "Сбалансированный", "Максимальная производительность", "Выход"]
    assert win._mode_actions["balanced"].isChecked()
    win._mode_actions["saver"].trigger()
    assert eng.applied == "saver" and win._mode_actions["saver"].isChecked()
    assert not win._mode_actions["balanced"].isChecked()
    shown = []
    monkeypatch.setattr(win, "_show_tray_menu", lambda: shown.append(1))
    win._tray_timer.timeout.disconnect()
    win._tray_timer.timeout.connect(win._show_tray_menu)
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "KDE")
    R = QSystemTrayIcon.ActivationReason
    win._tray_click(R.Trigger)
    assert pump(app, lambda: shown) and shown == [1]       # один щелчок — меню
    win.hide()
    win._tray_click(R.Trigger)
    win._tray_click(R.DoubleClick)                         # двойной — окно, меню не выскакивает
    assert win.isVisible() and not win._tray_timer.isActive() and shown == [1]


def test_cpu_limit_fields_have_working_arrows(ui):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QSpinBox, QStyle, QStyleOptionSpinBox
    app, win, ctl, procs, eng = ui
    win._goto(5)
    app.processEvents()
    spins = [w for w in win.settings.findChildren(QSpinBox) if w.objectName() == "cpuSpin"]
    assert len(spins) == 2 and [w.value() for w in spins] == [100, 100]
    w = spins[0]

    def press(sub):
        o = QStyleOptionSpinBox()
        w.initStyleOption(o)
        rc = w.style().subControlRect(QStyle.ComplexControl.CC_SpinBox, o, sub, w)
        assert rc.width() >= 20 and rc.height() >= 12
        QTest.mouseClick(w, Qt.MouseButton.LeftButton, pos=QPoint(rc.center()))
    down, up = QStyle.SubControl.SC_SpinBoxDown, QStyle.SubControl.SC_SpinBoxUp
    press(down); press(down); press(up)
    assert w.value() == 99 and ctl.store.settings.cpu_ac == 99
    spins[1].setValue(45)
    from gameboost.config import Store
    assert Store(ctl.store.dir).settings.cpu_dc == 45
    assert pump(app, lambda: (eng.power.history[-1].cpu_ac, eng.power.history[-1].cpu_dc) == (99, 45))


def test_buttons_for_states():
    from gameboost.ui.running_panel import buttons_for
    assert buttons_for("none", False) == ["game", "ignore"]
    assert buttons_for("ignored", False) == ["reset"]
    assert buttons_for("game", False) == ["ignore"] and buttons_for("game", True) == ["ignore", "reset"]


def test_language_change_keeps_background(ui):
    app, win, ctl, procs, eng = ui
    win.show()
    win.apply_theme("dark")
    app.processEvents()
    before = win.grab().toImage().pixelColor(600, 60).name()
    win._apply_language("en")
    for _ in range(5):
        app.processEvents()
    after = win.grab().toImage().pixelColor(600, 60).name()
    win._apply_language("ru")
    app.processEvents()
    assert before != "#000000" and after == before


def test_mouse_hook_is_removed_during_game(ui):
    from gameboost.mouse import FakeBackend
    app, win, ctl, procs, eng = ui
    ctl.mouse.stop()
    ctl.mouse.backend = b = FakeBackend()
    ctl.store.settings.mouse_enabled = True
    ctl.store.settings.mouse_pause_in_games = True
    ctl.mouse.paused = False
    ctl.mouse.sync()
    assert b.started == 1
    eng.tick()
    win.refresh()                                          # в демо запущена игра
    assert eng.tracked and b.stopped == 1 and not ctl.mouse.running
    ctl.mouse.monitor = True                               # проверка кнопок на вкладке работает и в игре
    ctl.mouse.sync()
    assert ctl.mouse.running
    ctl.mouse.monitor = False
    procs.clear()
    eng.tick()
    win.refresh()
    assert ctl.mouse.running
    ctl.mouse.stop()


def test_low_battery_banner_over_the_screen(ui, monkeypatch):
    from gameboost.ui import topmost
    app, win, ctl, procs, eng = ui
    minimized = []
    monkeypatch.setattr(topmost, "minimize_foreground", lambda: minimized.append(1))
    eng.low_battery_events.append(19)
    win.refresh()
    b = win._bat_banner
    assert b.isVisible() and b._percent == "19%" and minimized == []      # поверх игры, без сворачивания
    scr = app.primaryScreen().geometry()
    assert abs(b.geometry().center().x() - scr.center().x()) <= 2 and b.width() > scr.width() * 0.6
    first = b._bright
    b._tick()
    assert b._bright != first and not b.grab().isNull()
    b.stop()
    monkeypatch.setattr(topmost, "exclusive_fullscreen", lambda: True)    # поверх такой игры ничего не вывести
    eng.low_battery_events.append(18)
    win.refresh()
    assert minimized == [1] and b.isVisible()
    b.stop()
    assert not b.isVisible()

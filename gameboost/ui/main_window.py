"""Главное окно, трей, уведомления."""
from __future__ import annotations

import os
import sys
import time

from PySide6.QtCore import Signal, QFileInfo, Qt, QTimer
from PySide6.QtGui import QActionGroup, QCursor
from PySide6.QtWidgets import (QScrollArea, QApplication, QButtonGroup, QFrame, QHBoxLayout, QLabel, QMainWindow,
                             QMenu, QMessageBox, QPushButton, QStackedWidget, QSystemTrayIcon,
                             QVBoxLayout, QWidget)

from .. import i18n
from ..config import MODE_MAX, MODES, data_dir
from ..engine import Engine
from ..i18n import tr
from . import icons
from . import pick_dialog as dlg
from .monitor_page import MonitorPage
from .mouse_page import MousePage
from .pages import ExclusionsPage, GamesPage, HomePage, SettingsPage, _label
from . import backdrop
from .aurora import AuroraRoot, title_color
from .theme import stylesheet


def _is_native_exe(path: str) -> bool:
    if not sys.platform.startswith("linux"):
        return False
    from ..linux import is_elf
    return os.path.isfile(path) and os.access(path, os.X_OK) and is_elf(path)


class MainWindow(QMainWindow):
    _fan_enable_done = Signal(str)          # результат включения управления кулером (из фонового потока)
    _oc_enable_done = Signal(str)           # результат включения разгона Radeon на Linux
    def __init__(self, ctl, power):
        super().__init__()
        self.ctl = ctl
        self.power = power
        self.store = ctl.store
        self.setWindowTitle("PlayBoosted")
        self.setWindowIcon(icons.app_icon())
        self.resize(1080, 720)
        self.setMinimumSize(980, 600)
        self.setAcceptDrops(True)
        self._quitting = False
        self._asking = False
        self._toast_label: QLabel | None = None
        self._last_tray = None
        self._mode_actions: dict = {}
        self._overlay = None
        self._fps = None

        if backdrop.supported():
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)   # без этого Mica не видно
        self._popups = backdrop.PopupGlass(self, lambda: self.store.settings.theme == "dark",
                                           lambda: self.store.settings.backdrop)
        QApplication.instance().installEventFilter(self._popups)   # выпадающие списки и меню тоже полупрозрачные
        self._build_ui()
        ctl.toast.connect(self.toast)

        self.tray = None
        if QSystemTrayIcon.isSystemTrayAvailable():
            self._make_tray()

        self.apply_theme(self.store.settings.theme)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(1000)
        QTimer.singleShot(0, self.refresh)
        from .hotkey import GlobalHotkey
        self._hotkey = GlobalHotkey()
        self._hotkey.triggered.connect(self._hotkey_fired)
        self._hotkey.start()
        self._oc_banner = None
        self._bat_banner = None
        QTimer.singleShot(5000, self._fps_hint)
        if sys.platform != "win32":      # запасной вариант: сочетания работают хотя бы в окне программы
            from PySide6.QtGui import QKeySequence, QShortcut
            self._scs = []
            for seq, name in (("Ctrl+Shift+0", "overlay"), ("Ctrl+Shift+PgUp", "oc_up"), ("Ctrl+Shift+PgDown", "oc_down")):
                sc = QShortcut(QKeySequence(seq), self)
                sc.activated.connect(lambda n=name: self._hotkey._fire(n))    # общий фильтр: не сработает дважды
                self._scs.append(sc)

    # ------------------------------------------------------------ построение интерфейса
    def _build_ui(self, index: int = 0):
        ctl = self.ctl
        self._toast_label = None
        root = AuroraRoot()
        root.setObjectName("root")
        self.root = root
        self.setCentralWidget(root)       # старый корневой виджет Qt удалит сам
        h = QHBoxLayout(root)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)

        side = QFrame()
        side.setObjectName("sidebar")
        side.setFixedWidth(236)
        sv = QVBoxLayout(side)
        sv.setContentsMargins(18, 22, 18, 18)
        sv.setSpacing(6)
        logo_row = QHBoxLayout()
        lg = QLabel()
        lg.setPixmap(icons.app_icon().pixmap(44, 44))
        logo_row.addWidget(lg)
        lt = QVBoxLayout()
        lt.setSpacing(0)
        lt.addWidget(_label("PlayBoosted", "logo"))
        lt.addWidget(_label("ADVANCED", "logoSub"))
        logo_row.addLayout(lt)
        logo_row.addStretch(1)
        sv.addLayout(logo_row)
        sv.addSpacing(22)

        self.stack = QStackedWidget()
        self.home = HomePage(ctl)
        self.games = GamesPage(ctl)
        self.mousep = MousePage(ctl)
        self.monitor = MonitorPage(ctl)
        self.excl = ExclusionsPage(ctl)
        self.settings = SettingsPage(ctl)
        group = QButtonGroup(root)
        self.nav = []
        for i, (text, tip, page) in enumerate((
                (tr("Главная"), tr("Текущий режим, журнал событий"), self.home),
                (tr("Игры"), tr("Список игр: сканирование, ручное добавление"), self.games),
                (tr("Мышь"), tr("Антидребезг кнопок мыши"), self.mousep),
                (tr("Монитор"), tr("Температура, частоты и потребление GPU, CPU и батареи"), self.monitor),
                (tr("Исключения"), tr("Программы, которые не считаются играми"), self.excl),
                (tr("Настройки"), tr("Лимиты процессора, определение игр, автозапуск, язык"), self.settings))):
            b = QPushButton(text)
            b.setObjectName("nav")
            b.setCheckable(True)
            b.setToolTip(tip)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, i=i: self._goto(i))
            group.addButton(b)
            sv.addWidget(b)
            self.nav.append(b)
            if page is self.home:                 # в невысоком окне страница прокручивается, а не сжимает карточки
                sc = QScrollArea()
                sc.setWidgetResizable(True)
                sc.setFrameShape(QFrame.Shape.NoFrame)
                sc.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
                sc.setStyleSheet("QScrollArea{background:transparent;border:none;}")
                sc.viewport().setAutoFillBackground(False)
                sc.setWidget(page)
                self.stack.addWidget(sc)
            else:
                self.stack.addWidget(page)
        sv.addStretch(1)
        self.side_status = QFrame()
        self.side_status.setObjectName("sideStatus")
        self.side_status.setToolTip(tr("Что сейчас делает программа"))
        ss = QVBoxLayout(self.side_status)
        ss.setContentsMargins(14, 10, 14, 10)
        ss.setSpacing(2)
        self.side_title = _label("…", "h2", True)
        self.side_sub = _label("", "sub", True)
        ss.addWidget(self.side_title)
        ss.addWidget(self.side_sub)
        sv.addWidget(self.side_status)
        h.addWidget(side)

        right = QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(0)
        bar = QHBoxLayout()
        bar.setContentsMargins(28, 16, 20, 0)
        bar.addStretch(1)
        self.theme_btn = QPushButton()
        self.theme_btn.setToolTip(tr("Светлая / тёмная тема"))
        self.theme_btn.clicked.connect(self._toggle_theme)
        bar.addWidget(self.theme_btn)
        right.addLayout(bar)
        right.addWidget(self.stack, 1)
        rw = QWidget()
        rw.setLayout(right)
        h.addWidget(rw, 1)

        self.home.mode_chosen.connect(ctl.engine.set_mode)
        self.home.oc_changed.connect(self._oc_requested)
        self.home.fan_changed.connect(self._fan_requested)
        self.home.notice.connect(self.toast)
        self.home.fan_enable_requested.connect(self._enable_fan_control)
        self.home.oc_enable_requested.connect(self._enable_amd_overdrive)
        self._oc_enable_done.connect(self._amd_overdrive_finished)
        self._fan_enable_done.connect(self._fan_enable_finished)
        self.home.overlay_cb.blockSignals(True)
        self.home.overlay_cb.setChecked(self.store.settings.overlay)
        self.home.overlay_cb.blockSignals(False)
        self.home.overlay_toggled.connect(self._overlay_toggled)
        self.home.diagnostics_requested.connect(self._diagnostics)
        self.settings.theme_changed.connect(self.apply_theme)
        self.settings.backdrop_changed.connect(self.set_backdrop)
        self.settings.language_changed.connect(self._apply_language)

        self.stack.setCurrentIndex(index)
        self.nav[index].setChecked(True)
        self._last_tray = None
        self._theme_text(self.store.settings.theme)
        self.home.knob.set_dark(self.store.settings.theme == "dark")
        self.home.fan_knob.set_dark(self.store.settings.theme == "dark")

    def _apply_language(self, code: str):
        self.store.settings.language = code
        self.store.save()
        i18n.set_language(code)
        idx = self.stack.currentIndex()

        def rebuild():
            self._build_ui(idx)
            self.root.set_style(self.store.settings.backdrop == "aurora", self.store.settings.theme)   # фон новому окну
            self._fill_tray_menu()
            self.refresh()
        QTimer.singleShot(0, rebuild)      # не удаляем виджет изнутри его же сигнала

    # ------------------------------------------------------------ тема / навигация
    def _goto(self, i):
        self.stack.setCurrentIndex(i)
        if self.stack.widget(i) is self.excl:
            self.excl.refresh()

    def _theme_text(self, name: str):
        self.theme_btn.setText(tr("Светлая тема") if name == "dark" else tr("Тёмная тема"))   # на что переключим
        combo = getattr(getattr(self, "settings", None), "theme", None)
        if combo is not None:                     # список в Настройках всегда показывает текущую тему
            i = combo.findData(name)
            if i >= 0 and combo.currentIndex() != i:
                combo.blockSignals(True)
                combo.setCurrentIndex(i)
                combo.blockSignals(False)

    def _toggle_theme(self):
        self.apply_theme("dark" if self.store.settings.theme == "light" else "light")

    def apply_theme(self, name: str):
        self.store.settings.theme = name
        self.store.save()
        self.home.knob.set_dark(name == "dark")
        self.home.fan_knob.set_dark(name == "dark")
        kind = self.store.settings.backdrop
        aurora = kind == "aurora"
        glass = backdrop.glass_active(kind)
        QApplication.instance().setStyleSheet(
            stylesheet(name, icons.write_check_png(str(data_dir() / 'check.png')), glass, solid_popup=aurora,
                       arrows=icons.write_arrow_pngs(str(data_dir()), name)))
        self.root.set_style(aurora, name)
        backdrop.apply(self, name == "dark", "off" if aurora else kind)
        if aurora:
            backdrop.tint_caption(self, title_color(name), name == "dark")
        self._theme_text(name)

    def set_backdrop(self, kind: str):
        self.store.settings.backdrop = kind
        self.store.save()
        self.apply_theme(self.store.settings.theme)

    def showEvent(self, e):
        super().showEvent(e)
        kind = self.store.settings.backdrop
        backdrop.apply(self, self.store.settings.theme == "dark", "off" if kind == "aurora" else kind)
        if kind == "aurora":
            backdrop.tint_caption(self, title_color(self.store.settings.theme), self.store.settings.theme == "dark")

    # ------------------------------------------------------------ трей
    def _make_tray(self):
        self.tray = QSystemTrayIcon(icons.mode_icon(self.store.settings.mode), self)
        self._tray_menu = QMenu()
        self._tray_timer = QTimer(self)
        self._tray_timer.setSingleShot(True)
        self._tray_timer.timeout.connect(self._show_tray_menu)
        self.tray.setContextMenu(self._tray_menu)
        self._fill_tray_menu()
        self.tray.activated.connect(self._tray_click)
        self.tray.show()

    def _fill_tray_menu(self):
        if self.tray is None:
            return
        menu = self._tray_menu
        menu.clear()
        group = QActionGroup(menu)
        self._mode_actions = {}
        for key in MODES:
            a = menu.addAction(Engine.MODE_NAMES()[key])
            a.setCheckable(True)
            group.addAction(a)
            a.triggered.connect(lambda _=False, k=key: self._tray_mode(k))
            self._mode_actions[key] = a
        menu.addSeparator()
        menu.addAction(tr("Выход"), self.quit_app)
        self._last_tray = None

    def _tray_mode(self, mode: str):
        self.ctl.engine.set_mode(mode)
        self.refresh()

    TRAY_CLICK_MS = 250                          # ждём, не второй ли это щелчок двойного

    def _tray_click(self, reason):
        """Щелчок открывает меню режимов, двойной щелчок — окно."""
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick or (
                reason == QSystemTrayIcon.ActivationReason.Trigger and self._tray_menu_is_native()):
            self._tray_timer.stop()
            self._tray_menu.hide()
            self.show_window()
        elif reason == QSystemTrayIcon.ActivationReason.Trigger:
            self._tray_timer.start(self.TRAY_CLICK_MS)

    @staticmethod
    def _tray_menu_is_native() -> bool:
        """Ubuntu (GNOME): меню по щелчку открывает сама панель, а нам сообщает только о двойном."""
        return sys.platform.startswith("linux") and "gnome" in os.environ.get("XDG_CURRENT_DESKTOP", "").lower()

    def _show_tray_menu(self):
        self._tray_menu.popup(QCursor.pos())
        self._tray_menu.activateWindow()         # иначе меню не закроется щелчком мимо него

    def show_window(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def quit_app(self):
        self._quitting = True
        try:
            self._update_overlay({}, force_hide=True)     # прячет оверлей, гасит датчики и PresentMon
            self.ctl.energy.flush()
            self._hotkey.stop()
            if self._oc_banner is not None:
                self._oc_banner.hide()
            if self._bat_banner is not None:
                self._bat_banner.stop()
        except Exception:  # noqa: BLE001
            pass
        if self.tray:
            self.tray.hide()
        QApplication.instance().quit()

    def closeEvent(self, e):
        if self._quitting or self.tray is None:
            e.accept()
            return
        e.ignore()
        self.hide()
        if not getattr(self, "_hint_shown", False):
            self._hint_shown = True
            self.tray.showMessage(tr("PlayBoosted работает в трее"),
                                  tr("Окно закрыто, но мониторинг продолжается. Выход через значок в трее."),
                                  QSystemTrayIcon.MessageIcon.Information, 4000)

    # ------------------------------------------------------------ периодическое обновление
    def refresh(self):
        snap = self.ctl.engine.snapshot()
        self.home.update_state(snap, len(self.store.games))
        self.games.set_running({t["label"] for t in snap["tracked"]})
        m = self.ctl.mouse
        paused = bool(snap["tracked"]) and self.store.settings.mouse_pause_in_games
        if paused != m.paused:
            m.paused = paused
            m.sync()
        if m.dirty and time.time() - m._saved_at > 15:     # статистику пишем на диск не чаще раза в 15 с
            m.dirty, m._saved_at = False, time.time()
            self.store.save()
        mode = snap["effective"]
        word = Engine.MODE_NAMES()[mode]
        self.side_title.setText(word if snap["power_ok"] else tr("Ошибка питания"))
        self.side_sub.setText(snap["profile"].split(" · ")[0] + (
            "\n" + tr("Игр запущено: {n}", n=len(snap["tracked"])) if snap["tracked"] else ""))
        key = (mode, snap["power_ok"], snap["setting"], len(snap["tracked"]), i18n.current())
        if self.tray and key != self._last_tray:
            self._last_tray = key
            self.tray.setIcon(icons.mode_icon(mode, snap["power_ok"]))
            names = ", ".join(t["label"] for t in snap["tracked"]) or tr("нет игр")
            self.tray.setToolTip(tr("PlayBoosted: режим «{mode}»", mode=word) + "\n" + names)
            for k, a in self._mode_actions.items():
                a.setChecked(k == mode)
        self._update_overlay(snap, force_hide=bool(snap.get("paused")))   # пауза: оверлей и PresentMon выключены
        need_admin = snap["oc"]["error"] == "admin" or (snap.get("fan") or {}).get("error") == "admin"
        if need_admin and not getattr(self, "_admin_asked", False):
            self._admin_asked = True
            self._offer_admin()
        for ev in self.ctl.engine.pop_unknown():
            if ev.get("auto") and self.store.settings.smart:
                self._auto_add(ev)
            else:
                self._ask_unknown(ev)
        eng = self.ctl.engine
        while eng.low_battery_events:
            self._low_battery(eng.low_battery_events.popleft())
        while eng.smart_notes:
            self._smart_note(eng.smart_notes.popleft())

    def _hotkey_fired(self, name: str):
        if name == "overlay":
            self.home.overlay_cb.toggle()
        elif name == "oc_up":
            self.oc_step(+1)
        elif name == "oc_down":
            self.oc_step(-1)

    HOTKEY_MAX_LEVEL = 3                 # Critical требует подтверждения в окне, с клавиатуры не включается

    # Предупреждение о заряде рисуется поверх игры. Сворачиваем только игру в настоящем полноэкранном режиме, поверх
    # которой ничего не вывести. True = сворачивать любую (из-за этого можно проиграть, а часть игр вылетает)
    MINIMIZE_ALWAYS = False

    def _low_battery(self, percent: int):
        from . import topmost
        from .ocbanner import LowBatteryBanner
        if self._bat_banner is None:
            self._bat_banner = LowBatteryBanner()
        if topmost.exclusive_fullscreen() or (self.MINIMIZE_ALWAYS and self.ctl.engine.tracked):
            topmost.minimize_foreground()
        self._bat_banner.show_warning(tr("БАТАРЕЯ САДИТСЯ"), percent, tr("Подключите зарядку"))

    def _banner(self, text: str, color: str, sub: str = ""):
        from .ocbanner import OcBanner
        if self._oc_banner is None:
            self._oc_banner = OcBanner()
        self._oc_banner.show_message(text, color, sub)

    def oc_step(self, delta: int):
        """Ctrl+Shift+PgUp / PgDown: уровень разгона на шаг вверх или вниз, с крупным уведомлением на экране."""
        from .ocbanner import OFF_COLOR, WARN_COLOR, level_color
        from .pages import HomePage
        eng = self.ctl.engine
        oc = eng.snapshot()["oc"]
        if not oc["available"]:
            return self._banner(tr("РАЗГОН НЕДОСТУПЕН"), WARN_COLOR, tr("Видеокарта не поддерживается"))
        cur = int(oc["level"])
        new = max(0, min(self.HOTKEY_MAX_LEVEL, cur + (1 if delta > 0 else -1)))
        if new == cur == 0:
            return self._banner(tr("РАЗГОН ВЫКЛ"), OFF_COLOR)
        if new > 0 and self.store.settings.mode != MODE_MAX:
            eng.set_mode(MODE_MAX)                   # разгон сам включает максимальный режим
        if new != cur:
            eng.set_oc_level(new)
        oc = eng.snapshot()["oc"]
        pct = {1: 3, 2: 5, 3: 7, 4: 10}
        if oc["error"]:
            sub = {"admin": tr("Нужны права администратора"), "hot": tr("Разгон снят из-за перегрева"),
                   "notemp": tr("Разгон снят: видеокарта не отдаёт температуру"),
                   "dropped": tr("Разгон снят драйвером или другой программой"),
                   "stuck": tr("Разгон НЕ снят! Перезагрузите компьютер"),
                   "locked": tr("Эта видеокарта не даёт менять частоту"),
                   "unsupported": tr("Эта видеокарта не даёт менять частоту")}.get(oc["error"], tr("Разгон не включился, см. журнал"))
            return self._banner(tr("РАЗГОН НЕ ВКЛЮЧЁН"), "#f43f5e" if oc["error"] == "stuck" else WARN_COLOR, sub)
        lvl = int(oc["applied"])
        if lvl == 0:
            return self._banner(tr("РАЗГОН ВЫКЛ"), OFF_COLOR)
        sub = tr("+{mhz} МГц", mhz=oc["offset"])
        if new == cur and delta > 0:
            sub += "  ·  " + tr("выше только крутилкой")
        self._banner(tr("РАЗГОН") + f" {HomePage.OC_NAMES[lvl].upper()} +{pct[lvl]}%", level_color(lvl), sub)

    def _oc_requested(self, level: int):
        self._admin_asked = False                 # новая попытка: если прав не хватит, запросим их ещё раз
        self.ctl.engine.set_oc_level(level)

    def _enable_fan_control(self):
        """ThinkPad: одно нажатие на серую ручку — помощник включает управление кулером (без команд в терминале)."""
        from .. import roothelper
        if getattr(self, "_fan_enabling", False):
            return
        if not roothelper.available():
            self.toast(tr("Без пакета .deb это делается вручную: см. README_LINUX.md, раздел «Кулер»"))
            return
        self._fan_enabling = True
        self.toast(tr("Включаю управление кулером…"))
        import threading
        threading.Thread(target=lambda: self._fan_enable_done.emit(roothelper.fan_enable()), daemon=True).start()

    def _enable_amd_overdrive(self):
        """Radeon на Linux: помощник включает разгон в системе (параметр драйвера). Нужна перезагрузка."""
        from .. import roothelper
        if getattr(self, "_oc_enabling", False):
            return
        if not roothelper.available():
            self.toast(tr("Без пакета .deb это делается вручную: см. README_LINUX.md, раздел «Radeon»"))
            return
        self._oc_enabling = True
        self.toast(tr("Включаю разгон Radeon в системе, это займёт до минуты…"))
        import threading
        threading.Thread(target=lambda: self._oc_enable_done.emit(roothelper.amd_overdrive_enable()),
                         daemon=True).start()

    def _amd_overdrive_finished(self, code: str):
        self._oc_enabling = False
        if code in ("reboot", "ok"):
            from .. import gpuoc
            self.ctl.engine.oc = gpuoc.create_oc()
            self.toast(tr("Готово. Разгон заработает после перезагрузки компьютера") if code == "reboot"
                       else tr("Готово: разгон включён"))
        elif code == "admin":
            self.toast(tr("Система не дала разрешения"))
        else:
            self.toast(tr("Не получилось включить разгон Radeon"))
        self.refresh()

    def _fan_enable_finished(self, code: str):
        from .. import fan as fanmod
        self._fan_enabling = False
        eng = self.ctl.engine
        new = fanmod.create()
        with eng.lock:
            eng.fan = new
            eng.fan_error, eng._fan_fail_at = "", None
        if new.available:
            self.toast(tr("Готово: кулером можно управлять"))
        elif code == "reboot" or new.hint == "thinkpad_reboot":
            self.toast(tr("Готово. Управление кулером заработает после перезагрузки компьютера"))
        elif code == "admin":
            self.toast(tr("Система не дала разрешения"))
        else:
            self.toast(tr("Не получилось включить управление кулером"))
        self.refresh()

    def _fan_requested(self, level: int):
        self._admin_asked = False
        self.ctl.engine.set_fan_level(level)

    def _overlay_toggled(self, on: bool):
        self.store.settings.overlay = on
        self.store.save()
        self._update_overlay(self.ctl.engine.snapshot())
        if on and self._fps_needs_admin():
            self._offer_admin(fps=True)            # один раз за запуск: отказался — оверлей работает без FPS

    def _fps_needs_admin(self) -> bool:
        """FPS выключен из-за прав: счётчик кадров есть, а Windows к нему не пускает. Спрашиваем раз за запуск."""
        from .. import fps as fpsmod
        if getattr(self, "_fps_asked", False) or self._fps is None or not self._fps.available or fpsmod.can_trace():
            return False
        self._fps_asked = True
        return True

    def _fps_hint(self):
        """Оверлей включён с прошлого раза, а прав нет (запуск из Steam): не лезем с вопросом Windows, даём кнопку."""
        if self.store.settings.overlay and self.isVisible() and self._fps_needs_admin():
            self.toast(tr("Для FPS в оверлее нужны права администратора"), tr("Дать права"),
                       lambda: self._offer_admin(fps=True))

    def _update_overlay(self, snap: dict, force_hide: bool = False):
        """Оверлей виден в любом режиме, пока включён. FPS (PresentMon) считается, только когда идёт игра."""
        from .. import fps as fpsmod
        from ..sensors import Sensors
        from .overlay import OverlayWindow, format_lines
        sens = getattr(self, "_sensors_bg", None)
        if force_hide:
            if self._overlay is not None:
                self._overlay.hide()
            if self._fps is not None:
                self._fps.stop()
            if sens is not None:
                sens.stop()
            return
        if sens is None:                          # общий сборщик: счётчик энергии работает всегда, оверлей берёт отсюда же
            sens = self._sensors_bg = Sensors()
        show = self.store.settings.overlay
        sens.interval = 1.0 if show else 3.0
        sens.gpu_enabled = show or bool(snap["tracked"]) or snap["setting"] == MODE_MAX   # без игры не будим дискретную GPU
        if not sens.running:
            sens.start()
        d = sens.data or {}
        if d.get("ts") and d["ts"] != getattr(self, "_energy_ts", None):
            self._energy_ts = d["ts"]
            self.ctl.energy.add_sample(d)
        if not show:
            if self._overlay is not None:
                self._overlay.hide()
            if self._fps is not None:
                self._fps.stop()
            return
        if self._overlay is None:
            self._overlay = OverlayWindow()
        if self._fps is None:
            self._fps = fpsmod.FpsMeter()
        if snap["tracked"]:
            self._fps.start(snap["tracked"][0]["pid"])
        else:
            self._fps.stop()
        s = self.store.settings
        self._overlay.set_lines(format_lines(snap["oc"], d, self._fps.current(), self._fps.available,
                                             energy=self.ctl.energy, tariff=s.tariff, currency=s.currency))
        if not self._overlay.isVisible():
            self._overlay.show()
        self._fullscreen_hint(snap)

    def _fullscreen_hint(self, snap: dict, probe=None):
        """Игра в настоящем полноэкранном режиме: Windows не рисует поверх неё чужие окна, оверлея не видно.
        Один раз на каждую игру подсказываем включить в игре «Окно без рамки»."""
        if not snap.get("tracked"):
            return
        now = time.monotonic()
        if now - getattr(self, "_fs_at", 0.0) < 3:
            return
        self._fs_at = now
        from . import topmost
        if not (probe or topmost.exclusive_fullscreen)():
            return
        t = snap["tracked"][0]
        key = (t.get("exe") or t.get("name") or "").lower()
        noted = self.__dict__.setdefault("_fs_noted", set())
        if key in noted:
            return
        noted.add(key)
        text = tr("{name} в полноэкранном режиме: поверх него Windows не показывает оверлей. "
                  "Включите в настройках игры «Окно без рамки»", name=t.get("label") or t.get("name") or "")
        self.ctl.engine._log(text)
        self.toast(text)
        if self.tray:
            self.tray.showMessage("PlayBoosted", text, QSystemTrayIcon.MessageIcon.Information, 8000)

    def _offer_admin(self, fps: bool = False):
        """Без наших вопросов: сразу просим права у системы. На Windows это один раз, дальше программа сама
        запускается с правами (задача планировщика); на Linux из пакета .deb права вообще не нужны."""
        from .elevate import relaunch_as_admin
        if relaunch_as_admin():
            if sys.platform == "win32":
                self.quit_app()
            else:                                # Linux без пакета: ждём пароля, новая копия сама закроет эту
                self.toast(tr("Подтвердите в окне системы: это нужно для разгона и кулера"))
        else:
            self.toast(tr("Без прав администратора FPS не считается, остальное в оверлее работает") if fps else
                       tr("Без прав администратора разгон и кулер не работают"))

    # ------------------------------------------------------------ уведомления и вопросы
    def toast(self, text: str, action: str = "", on_action=None):
        """Короткая надпись внизу окна. Если передано действие — с одной кнопкой и подольше."""
        from PySide6.QtWidgets import QFrame, QHBoxLayout, QPushButton
        if self._toast_label is None:
            box = QFrame(self)
            box.setObjectName("toast")
            lay = QHBoxLayout(box)
            lay.setContentsMargins(18, 8, 10, 8)
            lay.setSpacing(12)
            box.text = QLabel(box)
            box.btn = QPushButton(box)
            box.btn.setCursor(Qt.CursorShape.PointingHandCursor)
            lay.addWidget(box.text)
            lay.addWidget(box.btn)
            box.timer = QTimer(box)
            box.timer.setSingleShot(True)
            box.timer.timeout.connect(box.hide)
            box.action = None

            def clicked(*_):                     # Qt передаёт сюда «нажата ли»: игнорируем
                act, box.action = box.action, None
                box.hide()
                if act is not None:
                    act()
            box.btn.clicked.connect(clicked)
            self._toast_label = box
        t = self._toast_label
        dark = self.store.settings.theme == "dark"
        bg, fg, br = ("#2b2b30", "#f1f5f9", "#4b5060") if dark else ("#ffffff", "#0f172a", "#cbd5e1")
        t.setStyleSheet(f"QFrame#toast{{background:{bg};border:1px solid {br};border-radius:14px;}}"
                        f"QFrame#toast QLabel{{background:transparent;color:{fg};font-size:13px;}}")
        t.text.setText(text)
        t.action = on_action if (action and on_action) else None    # одна постоянная связь кнопки, без переподключений
        t.btn.setVisible(t.action is not None)
        if t.action is not None:
            t.btn.setText(action)
        t.adjustSize()
        t.move(max(8, (self.width() - t.width()) // 2), self.height() - t.height() - 24)
        t.show()
        t.raise_()
        t.timer.start(9000 if action else 4500)

    def _auto_add(self, ev: dict):
        """Умный режим: пойманная по нагрузке игра сразу попадает в список, без вопроса."""
        g = self.ctl.add_running(ev["proc"], ev.get("exe") or "", ev["name"])
        self.ctl.engine._log(tr("Добавлено в список игр: {name}", name=ev["name"]))
        self.toast(tr("Добавлено в список игр: {name}", name=ev["name"]), tr("Это не игра"),
                   lambda: (self.ctl.ignore_process(ev["proc"]),
                            self.toast(tr("{name} добавлен в исключения", name=ev["proc"]))))
        if self.tray and not self.isVisible():
            self.tray.showMessage("PlayBoosted", tr("Добавлено в список игр: {name}", name=ev["name"]),
                                  QSystemTrayIcon.MessageIcon.Information, 4000)
        return g

    def _smart_note(self, note: dict):
        """Решение умного режима: короткая надпись; у решений про игру — кнопка «Не трогай эту игру»."""
        gid = note.get("game_id") or ""
        if note.get("action") == "leave" and gid:
            def leave(gid=gid):
                name = self.ctl.engine.leave_game_alone(gid)
                self.ctl.games_changed.emit()
                if name:
                    self.toast(tr("{name}: больше не трогаю", name=name))
            self.toast(note["text"], tr("Не трогай эту игру"), leave)
        else:
            self.toast(note["text"])
        if self.tray and not self.isVisible():
            self.tray.showMessage("PlayBoosted", note["text"], QSystemTrayIcon.MessageIcon.Information, 4000)

    def _ask_unknown(self, ev: dict):
        if self._asking:
            self.ctl.engine.unknown_events.append(ev)   # вернём в очередь, спросим позже
            return
        self._asking = True
        if self.tray:
            self.tray.showMessage(tr("Похоже, это игра"),
                                  tr("{proc} сильно грузит GPU.", proc=ev["proc"]),
                                  QSystemTrayIcon.MessageIcon.Information, 5000)
        box = QMessageBox(self)
        box.setWindowTitle(tr("PlayBoosted: найдена игра"))
        box.setIcon(QMessageBox.Icon.Question)
        box.setText(tr("«{name}» (процесс {proc}) долго грузит 3D-движок GPU.\n\n"
                       "Это игра? Если да, добавлю в список.",
                       name=ev["name"], proc=ev["proc"]))
        add = box.addButton(tr("Это игра, добавить"), QMessageBox.ButtonRole.AcceptRole)
        no = box.addButton(tr("Не игра, исключить"), QMessageBox.ButtonRole.DestructiveRole)
        box.addButton(tr("Позже"), QMessageBox.ButtonRole.RejectRole)

        def done(_):
            self._asking = False
            clicked = box.clickedButton()
            if clicked is add and ev.get("exe"):
                self.ctl.add_exe(ev["exe"], ev["name"])
                self.toast(tr("Добавлено: {name}", name=ev["name"]))
            elif clicked is no:
                self.ctl.ignore_process(ev["proc"])
                self.toast(tr("{name} добавлен в исключения", name=ev["proc"]))
        box.finished.connect(done)
        box.setWindowModality(Qt.WindowModality.NonModal)
        box.show()

    def _diagnostics(self):
        text = self.power.diagnostics() or tr("нет данных")
        self.ctl.engine._log(tr("Диагностика:\n{info}", info=text))
        QMessageBox.information(self, tr("Диагностика питания"), text)

    # ------------------------------------------------------------ drag & drop
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        for url in e.mimeData().urls():
            path = url.toLocalFile()
            if path.lower().endswith(".lnk"):
                target = QFileInfo(path).symLinkTarget()
                if target:
                    path = target
            if os.path.isdir(path):
                self._goto_games()
                self.ctl.add_folder(path)
            elif path.lower().endswith(".exe") or _is_native_exe(path):
                self._goto_games()
                self.games.add_exe(path)

    def _goto_games(self):
        self.stack.setCurrentIndex(1)
        self.nav[1].setChecked(True)

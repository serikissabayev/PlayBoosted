"""Страницы: Главная, Игры, Исключения, Настройки."""
from __future__ import annotations

import os
import sys

from PySide6.QtCore import Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QBoxLayout, QButtonGroup, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFrame,
                             QGridLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                             QMenu, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QSpinBox,
                             QToolButton, QVBoxLayout, QWidget)

from .. import autostart
from ..i18n import tr
from . import icons
from . import pick_dialog as dlg
from .knob import FAN_ANGLES, FAN_COLORS, OcKnob
from .running_panel import RunningPanel


def source_name(key: str) -> str:
    return {"steam": "Steam", "epic": "Epic", "gog": "GOG",
            "folder": tr("Папка"), "manual": tr("Вручную")}.get(key, key)


SOURCE_KEYS = ("steam", "epic", "gog", "folder", "manual")


def _label(text="", obj=None, wrap=False, tip=""):
    l = QLabel(text)
    if obj:
        l.setObjectName(obj)
    l.setWordWrap(wrap)
    if tip:
        l.setToolTip(tip)
    return l


def _page_layout(page: QWidget) -> QVBoxLayout:
    page.setObjectName("page")
    lay = QVBoxLayout(page)
    lay.setContentsMargins(28, 24, 28, 20)
    lay.setSpacing(16)
    return lay


def _tip(widget, text: str):
    widget.setToolTip(text)
    return widget


# ====================================================================== Главная
class HomePage(QWidget):
    mode_chosen = Signal(str)
    oc_changed = Signal(int)
    fan_changed = Signal(int)
    notice = Signal(str)                        # короткое пояснение внизу окна (вместо диалогов)
    fan_enable_requested = Signal()             # ThinkPad: включить управление кулером одним нажатием
    oc_enable_requested = Signal()              # Radeon на Linux: включить разгон в системе одним нажатием
    overlay_toggled = Signal(bool)
    diagnostics_requested = Signal()

    def __init__(self, ctl):
        super().__init__()
        self.ctl = ctl
        lay = _page_layout(self)
        lay.addWidget(_label(tr("Главная"), "h1"))

        card = QFrame()
        card.setObjectName("statusCard")
        card.setToolTip(tr("Текущий режим питания ноутбука и запущенные игры"))
        cl = QBoxLayout(QBoxLayout.Direction.LeftToRight, card)
        cl.setContentsMargins(24, 22, 24, 22)
        cl.setSpacing(20)
        self.card_layout = cl
        head_row = QHBoxLayout()
        head_row.setSpacing(20)
        self.icon = QLabel()
        self.icon.setFixedSize(84, 84)
        head_row.addWidget(self.icon)
        txt = QVBoxLayout()
        txt.setSpacing(4)
        self.title = _label("…", "big")
        self.sub = _label("", "sub", True)
        self.games_line = _label("", "sub", True)
        txt.addWidget(self.title)
        txt.addWidget(self.sub)
        txt.addWidget(self.games_line)
        head_row.addLayout(txt, 1)
        cl.addLayout(head_row, 1)
        seg = QVBoxLayout()
        seg.setSpacing(6)
        top = QHBoxLayout()
        top.setSpacing(12)
        self.fan_knob = OcKnob(FAN_ANGLES, FAN_COLORS, zero_text="AUTO", title="FAN", confirm_last=False)
        self.fan_knob.level_requested.connect(self._fan_turned)
        self.fan_knob.locked_clicked.connect(self._fan_locked)
        self._fan_snap: dict = {}
        top.addWidget(self.fan_knob)
        self.knob = OcKnob(title="GPU")
        self.knob.level_requested.connect(self._knob_turned)
        self.knob.locked_clicked.connect(self._knob_locked)
        self._oc_snap: dict = {}
        top.addWidget(self.knob)
        caps = QVBoxLayout()
        caps.setSpacing(4)
        caps.addStretch(1)
        self.oc_caption = _label("", "sub", True)
        self.oc_caption.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.oc_caption.setWordWrap(False)
        self.oc_caption.setMinimumWidth(200)
        self.fan_caption = _label("", "sub", True)
        self.fan_caption.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.fan_caption.setWordWrap(False)
        caps.addWidget(self.oc_caption)
        caps.addWidget(self.fan_caption)
        caps.addStretch(1)
        top.addLayout(caps, 1)
        seg.addLayout(top)
        seg.addWidget(_label(tr("Управление"), "sub"), 0, Qt.AlignmentFlag.AlignRight)
        row = QHBoxLayout()
        row.setSpacing(6)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.seg_buttons = {}
        for key, text, obj, tip in (
                ("auto", tr("Авто"), "seg",
                 tr("Режим переключается сам: игровой при запуске игры, тихий когда игр нет")),
                ("game", tr("Игра"), "seg",
                 tr("Всегда держать игровой режим (максимальная производительность), даже если игр нет")),
                ("quiet", tr("Тихий"), "segQuiet",
                 tr("Всегда держать тихий режим (экономия энергии), даже если запущена игра"))):
            b = QPushButton(text)
            b.setCheckable(True)
            b.setObjectName(obj)
            b.setToolTip(tip)
            b.clicked.connect(lambda _=False, k=key: self.mode_chosen.emit(k))
            self.group.addButton(b)
            self.seg_buttons[key] = b
            row.addWidget(b)
        seg.addLayout(row)
        self.overlay_cb = QCheckBox(tr("Оверлей (FPS, частоты, температуры)") + "   Ctrl+Shift+0")
        self.overlay_cb.setToolTip(tr("Полоса поверх экрана сверху: FPS, частота ядра и памяти GPU, температуры, текущий разгон. "
                                      "Работает в любом режиме. Включить или выключить: Ctrl+Shift+0, даже из игры. "
                                      "В игру ничего не внедряется. Для FPS нужен PresentMon.exe рядом с программой"))
        self.overlay_cb.toggled.connect(self.overlay_toggled)
        seg.addWidget(self.overlay_cb, 0, Qt.AlignmentFlag.AlignRight)
        seg_box = QWidget()                       # фиксированная высота: при узком окне крутилка не наезжает на кнопки
        seg_box.setLayout(seg)
        seg.setContentsMargins(0, 0, 0, 0)
        seg_box.setFixedHeight(196)
        seg_box.setMinimumWidth(470)
        cl.addWidget(seg_box)
        lay.addWidget(card)

        mini = QHBoxLayout()
        mini.setSpacing(14)
        self.m_games = self._mini(mini, tr("Игр в базе"),
                                  tr("Сколько игр в вашем списке. Для них игровой режим включается сразу при запуске"))
        self.m_gpu = self._mini(mini, tr("Загрузка GPU (3D)"),
                                tr("Какие программы сейчас сильнее всего грузят 3D-движок видеокарты"))
        self.m_gpu_src = self._mini(mini, tr("Видеокарта"), tr("Видеокарта, которую нашла программа"))
        lay.addLayout(mini)

        self.running = RunningPanel(ctl)
        lay.addWidget(self.running, 0)

        head = QHBoxLayout()
        head.addWidget(_label(tr("Журнал событий"), "h2", tip=tr("Что делала программа: запуски игр, смена режимов, ошибки")))
        head.addStretch(1)
        self.warn = _label("", "warn")
        head.addWidget(self.warn)
        b = QPushButton(tr("Диагностика питания"))
        b.setToolTip(tr("Показать, какой режим питания и лимит процессора сейчас стоят в Windows"))
        b.clicked.connect(self.diagnostics_requested)
        head.addWidget(b)
        lay.addLayout(head)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(400)
        self.log.setMaximumHeight(120)
        self.log.setMinimumHeight(64)
        lay.addWidget(self.log, 1)
        self._tail_spacer = QWidget()
        lay.addWidget(self._tail_spacer, 1)
        self._lay = lay
        self.running.expanded_changed.connect(self._on_running_toggled)
        self._last_log_len = 0
        self._last_mode = None

    def _on_running_toggled(self, expanded: bool):
        self._lay.setStretchFactor(self.running, 3 if expanded else 0)
        self._lay.setStretchFactor(self._tail_spacer, 0 if expanded else 1)
        self._tail_spacer.setVisible(not expanded)

    def _mini(self, parent_layout, caption, tip="", extra=None):
        f = QFrame()
        f.setObjectName("miniCard")
        f.setToolTip(tip)
        v = QVBoxLayout(f)
        v.setContentsMargins(16, 12, 16, 12)
        v.setSpacing(2)
        head = QHBoxLayout()
        head.addWidget(_label(caption, "sub"))
        head.addStretch(1)
        for b in extra or []:
            head.addWidget(b)
        v.addLayout(head)
        val = _label("—", "h2", True)
        v.addWidget(val)
        parent_layout.addWidget(f, 1)
        return val

    def sizeHint(self):                          # noqa: N802
        return self.minimumSizeHint()           # в прокрутке занимаем ровно окно, если хватает места

    def resizeEvent(self, e):                    # noqa: N802
        """Узкое окно: панель управления (крутилка, кнопки) уходит под заголовок, ничего не наезжает."""
        narrow = self.width() < 900
        d = QBoxLayout.Direction.TopToBottom if narrow else QBoxLayout.Direction.LeftToRight
        if self.card_layout.direction() != d:
            self.card_layout.setDirection(d)
        super().resizeEvent(e)

    OC_NAMES = {0: "", 1: "Low", 2: "Medium", 3: "High", 4: "Critical"}

    def _knob_turned(self, level: int):
        """Поворот крутилки разгона. Подтверждение только для Critical; режим «Игра» включается сам."""
        if level == 4 and not dlg.confirm(
                self, tr("Разгон GPU: Critical"),
                tr("Critical: +10% к частоте видеокарты. Это уже много: возможны артефакты на экране, вылеты игры "
                   "и сильный нагрев. Если что-то пойдёт не так, просто поверните ручку обратно. Включить?"),
                tr("Включить Critical"), tr("Отмена")):
            return
        smart_game = self._oc_snap.get("smart_auto_game", False)
        if level > 0 and not self._oc_snap.get("game", False) and not smart_game:
            self.mode_chosen.emit("game")
            self.notice.emit(tr("Включён режим «Игра»: разгон работает в нём"))
        elif smart_game:
            self.notice.emit(tr("Запомнил разгон для этой игры: дальше он будет включаться сам") if level
                             else tr("Для этой игры разгон больше не включается"))
        self.oc_changed.emit(level)

    def _knob_locked(self):
        if self._oc_snap.get("hint") in ("amd_od", "amd_od_reboot"):
            self.oc_enable_requested.emit()          # Radeon на Linux: включить разгон в системе
            return
        if not self._oc_snap.get("available", False):
            self.notice.emit(tr("Эта видеокарта не поддерживает разгон"))

    def _fan_turned(self, level: int):
        self.fan_changed.emit(level)

    def _fan_locked(self):
        hint = self._fan_snap.get("hint", "")
        if hint in ("thinkpad", "thinkpad_reboot"):    # ещё раз пробуем включить сразу, без перезагрузки
            self.fan_enable_requested.emit()
            return
        self.notice.emit(self._fan_unavailable_text(hint))

    @staticmethod
    def _fan_unavailable_text(hint: str) -> str:
        if hint == "thinkpad":
            return tr("ThinkPad: нажмите на ручку FAN, и программа включит управление кулером")
        if hint == "thinkpad_reboot":
            return tr("Управление кулером включено, заработает после перезагрузки компьютера")
        return tr("Этот компьютер не даёт программам управлять кулером, им командует сам ноутбук")

    def blink(self, btn, times: int = 6, ms: int = 160):
        if getattr(btn, "_blinking", False):
            return
        btn._blinking = True
        state = {"n": 0}

        def step():
            on = state["n"] % 2 == 0
            btn.setProperty("blink", on)
            btn.style().unpolish(btn)
            btn.style().polish(btn)
            state["n"] += 1
            if state["n"] < times * 2:
                QTimer.singleShot(ms, step)
            else:
                btn.setProperty("blink", False)
                btn.style().unpolish(btn)
                btn.style().polish(btn)
                btn._blinking = False
        step()

    def _update_oc(self, snap: dict):
        oc = snap["oc"]
        game = snap["setting"] == "game"
        self.knob.set_active(bool(oc["available"]))
        sm = snap.get("smart") or {}
        self._oc_snap = {"game": game, "available": oc["available"], "hint": oc.get("hint", ""),
                         "smart_auto_game": bool(sm.get("on")) and snap["setting"] == "auto" and bool(sm.get("game_ids"))}
        self.knob.set_level(oc["level"])
        name = self.OC_NAMES[oc["level"]]
        pct = {1: 3, 2: 5, 3: 7, 4: 10}.get(oc["level"], 0)
        if not oc["available"] and oc.get("hint") == "amd_od":
            txt = tr("Разгон: нажмите на ручку, чтобы включить")
        elif not oc["available"] and oc.get("hint") == "amd_od_reboot":
            txt = tr("Разгон заработает после перезагрузки компьютера")
        elif not oc["available"]:
            txt = tr("Разгон GPU недоступен для этой видеокарты")
            if oc["vendor"] == "AMD":
                txt = tr("Разгон для этой Radeon пока не поддерживается")
        elif oc["error"] == "stuck":
            txt = tr("Снимаю разгон, пробую ещё раз…")
        elif oc["error"] == "admin":
            txt = tr("Разгон: жду разрешения системы")
        elif oc["error"] == "hot":
            txt = tr("Разгон снят из-за перегрева")
        elif oc["error"] in ("locked", "unsupported"):
            txt = tr("Эта видеокарта не даёт менять частоту")
        elif oc["error"]:
            txt = tr("Разгон не включился, см. журнал")
        elif oc["applied"]:
            txt = tr("Разгон GPU: {name} +{pct}% (+{mhz} МГц)", name=name, pct=pct, mhz=oc["offset"])
        elif oc.get("actual") == 0:
            txt = tr("Разгон GPU: выкл (в драйвере 0 МГц)")
        else:
            txt = tr("Разгон GPU: выкл")
        self.oc_caption.setText(txt)
        tip = tr("Разгон видеокарты: точки сверху Low 3%, Medium 5%, High 7%, Critical 10% от максимальной частоты. "
                 "Поворот ручки сам включает режим «Игра». Разгон снимается, если выбрать «Авто» или «Тихий», "
                 "при закрытии программы и при нагреве видеокарты до 87°C")
        if oc["error"] == "stuck":
            tip += "\n" + tr("Если надпись не пропадает минуту, перезагрузите компьютер: после перезагрузки частота всегда заводская")
        tip += "\n" + tr("С клавиатуры, даже из игры: Ctrl+Shift+PgUp выше, Ctrl+Shift+PgDown ниже (до High)")
        if oc["name"]:
            tip += "\n" + oc["name"]
        self.knob.setToolTip(tip)
        self.oc_caption.setToolTip(tip)

    FAN_PCT = {1: 35, 2: 60, 3: 100}

    def _update_fan(self, snap: dict):
        f = snap.get("fan") or {}
        self._fan_snap = f
        avail = bool(f.get("available"))
        self.fan_knob.set_active(avail)
        levels = set(f.get("levels") or [])
        self.fan_knob.disabled_levels = {i for i in range(1, 4) if avail and i not in levels}
        self.fan_knob.set_level(int(f.get("level", 0)) if avail else 0)
        names = {0: tr("Авто"), 1: tr("Низкий"), 2: tr("Средний"), 3: tr("Максимум")}
        lvl = int(f.get("level", 0))
        rpm = [r for r in (f.get("rpm") or []) if r > 0]
        rpm_txt = ("  ·  " + " / ".join(str(r) for r in rpm) + " " + tr("об/мин")) if rpm else ""
        if not avail and f.get("hint") == "thinkpad":
            txt = tr("Кулер: нажмите на ручку, чтобы включить")
        elif not avail and f.get("hint") == "thinkpad_reboot":
            txt = tr("Кулер: заработает после перезагрузки компьютера")
        elif not avail:
            txt = tr("Кулер: управление недоступно")
        elif f.get("error") == "admin":
            txt = tr("Кулер: жду разрешения системы")
        elif f.get("error") in ("unsupported",):
            txt = tr("Кулер: этот компьютер не даёт менять обороты")
        elif f.get("error"):
            txt = tr("Кулер: не получилось, пробую ещё раз")
        elif (snap.get("smart") or {}).get("fan_boost"):
            txt = tr("Кулер: Максимум (в игре жарко, вернётся в «Авто» сам)") + rpm_txt
        elif lvl == 0 and f.get("note") == "hot":
            txt = tr("Кулер: Авто (включилось само, было жарко)") + rpm_txt
        elif lvl == 0:
            txt = tr("Кулер: Авто") + rpm_txt
        else:
            txt = tr("Кулер: {name} {pct}%", name=names[lvl], pct=self.FAN_PCT[lvl]) + rpm_txt
        self.fan_caption.setText(txt)
        if avail:
            tip = tr("Кулер: AUTO управляет ноутбук, дальше Низкий 35%, Средний 60%, Максимум 100%. "
                     "Если на «Низком» или «Среднем» станет жарко (видеокарта {g}°C, процессор {c}°C), кулер сам вернётся "
                     "в «Авто». При закрытии программы тоже возвращается «Авто»", g=83, c=90)
            if levels == {0, 3}:
                tip += "\n" + tr("У этого ноутбука есть только «Авто» и «Максимум»")
            if f.get("name"):
                tip += "\n" + f["name"]
        else:
            tip = self._fan_unavailable_text(f.get("hint", ""))
        self.fan_knob.setToolTip(tip)
        self.fan_caption.setToolTip(tip)

    def update_state(self, snap: dict, n_games: int):
        self._update_oc(snap)
        self._update_fan(snap)
        mode = snap["effective"]
        key = (mode, snap["power_ok"])
        if key != self._last_mode:
            self._last_mode = key
            self.icon.setPixmap(icons.mode_pixmap(mode, 84, snap["power_ok"]))
        self.title.setText({"game": tr("Игровой режим"), "light": tr("Режим лёгкой игры")}.get(mode, tr("Тихий режим")))
        self.sub.setText(snap["profile"])
        running = snap["tracked"]
        if running:
            self.games_line.setText(tr("Сейчас запущено: {games}",
                                       games=", ".join(f"{t['label']} (PID {t['pid']})" for t in running)))
        else:
            self.games_line.setText(tr("Игры не запущены, ноутбук экономит энергию") if mode == "quiet"
                                    else tr("Режим включён вручную"))
        btn = self.seg_buttons[snap["setting"]]
        if not btn.isChecked():
            btn.setChecked(True)
        self.m_games.setText(str(n_games))
        top = snap["top_gpu"]
        self.m_gpu.setText(", ".join(f"{n} {u:.0f}%" for n, _, u in top[:2]) if top else tr("простаивает"))
        from .. import gpuinfo
        self.m_gpu_src.setText(gpuinfo.label() or tr("не определена"))
        self.m_gpu_src.setToolTip(tr("Видеокарта, которую нашла программа") + "\n" +
                                  "\n".join(f"{g['vendor']} {g['name']}".strip() for g in gpuinfo.detect()) +
                                  "\n" + tr("Нагрузку по программам считает: {src}", src=snap["gpu_status"]))
        self.warn.setText("" if snap["power_ok"] else tr("Не удаётся переключить питание. См. журнал"))
        self.running.refresh()
        lines = snap["log"]
        if len(lines) != self._last_log_len:
            self._last_log_len = len(lines)
            self.log.setPlainText("\n".join(reversed(lines)))


# ====================================================================== Игры
class GameCard(QFrame):
    toggled = Signal(str, bool)
    removed = Signal(str)
    renamed = Signal(str)
    open_folder = Signal(str)
    profile_toggled = Signal(str)

    W, H = 220, 236

    def __init__(self, game):
        super().__init__()
        self.game = game
        self.setObjectName("card")
        self.setFixedSize(self.W, self.H)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(6)
        self.tile = QLabel()
        self.tile.setPixmap(icons.tile_pixmap(game.name, self.W - 20, 112))
        self.tile.setFixedHeight(112)
        lay.addWidget(self.tile)
        tl = QVBoxLayout(self.tile)
        tl.setContentsMargins(8, 8, 8, 8)
        brow = QHBoxLayout()
        self.light = QLabel(tr("лёгкая"))
        self.light.setObjectName("badgeQuiet")
        self.light.setToolTip(tr("Лёгкая игра: энергосбережение, но процессор без лимита"))
        self.light.setVisible(game.profile == "light")
        brow.addWidget(self.light)
        brow.addStretch(1)
        self.badge = QLabel(game.api or "—")
        self.badge.setObjectName("badge")
        self.badge.setToolTip(tr("Графический API игры (определён по файлам)"))
        brow.addWidget(self.badge)
        tl.addLayout(brow)
        tl.addStretch(1)
        self.run = QLabel(tr("запущена"))
        self.run.setObjectName("pillRun")
        self.run.setVisible(False)
        self.name = _label(game.name, "h2")
        self.name.setMaximumHeight(22)
        self.name.setToolTip("\n".join(game.exes) or game.name)
        lay.addWidget(self.name)
        n = len(game.exes)
        sub = tr("{src} · exe: {n}", src=source_name(game.source), n=n)
        row = QHBoxLayout()
        row.addWidget(_label(sub, "sub", tip=tr("Где найдена игра и сколько исполняемых файлов отслеживается")))
        row.addStretch(1)
        row.addWidget(self.run)
        lay.addLayout(row)
        row2 = QHBoxLayout()
        self.chk = QCheckBox(tr("Отслеживать"))
        self.chk.setToolTip(tr("Если выключить, при запуске этой игры режим питания не изменится"))
        self.chk.setChecked(game.enabled)
        self.chk.toggled.connect(self._on_toggle)
        row2.addWidget(self.chk)
        row2.addStretch(1)
        mb = QToolButton()
        mb.setText(tr("Ещё"))
        mb.setToolTip(tr("Переименовать, сменить профиль, открыть папку или удалить игру из списка"))
        mb.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        m = QMenu(mb)
        m.addAction(tr("Переименовать"), lambda: self.renamed.emit(game.id))
        m.addAction(tr("Сделать обычной игрой") if game.profile == "light"
                    else tr("Сделать лёгкой (энергосбережение, CPU без лимита)"),
                    lambda: self.profile_toggled.emit(game.id))
        m.addAction(tr("Открыть папку"), lambda: self.open_folder.emit(game.id))
        m.addSeparator()
        m.addAction(tr("Удалить из списка"), lambda: self.removed.emit(game.id))
        mb.setMenu(m)
        row2.addWidget(mb)
        lay.addLayout(row2)
        self._style()

    def _on_toggle(self, on):
        self.toggled.emit(self.game.id, on)
        self.game.enabled = on
        self._style()

    def _style(self):
        self.setProperty("off", not self.game.enabled)
        self.style().unpolish(self)
        self.style().polish(self)

    def set_running(self, on: bool):
        self.run.setVisible(on)


class GamesPage(QWidget):
    def __init__(self, ctl):
        super().__init__()
        self.ctl = ctl
        self.cards: dict[str, GameCard] = {}
        self._running: set[str] = set()
        lay = _page_layout(self)

        head = QHBoxLayout()
        head.addWidget(_label(tr("Игры"), "h1"))
        self.count = _label("", "sub")
        head.addWidget(self.count)
        head.addStretch(1)
        b1 = QPushButton(tr("Добавить игру"))
        b1.setToolTip(tr("Выбрать .exe файл игры вручную (например, из торрента)"))
        b1.clicked.connect(self.add_game_dialog)
        b2 = QPushButton(tr("Добавить папку"))
        b2.setToolTip(tr("Выбрать папку с игрой или с несколькими играми, программа найдёт их сама"))
        b2.clicked.connect(self.add_folder_dialog)
        self.scan_btn = QPushButton(tr("Пересканировать"))
        self.scan_btn.setObjectName("primary")
        self.scan_btn.setToolTip(tr("Найти установленные игры: Steam, Epic, GOG и типовые папки"))
        self.scan_btn.clicked.connect(ctl.start_scan)
        for b in (b1, b2, self.scan_btn):
            head.addWidget(b)
        lay.addLayout(head)

        filt = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText(tr("Поиск по названию…"))
        self.search.setToolTip(tr("Фильтр списка по названию игры"))
        self.search.textChanged.connect(self.rebuild)
        self.src = QComboBox()
        self.src.setToolTip(tr("Показать игры только из выбранного источника"))
        self.src.addItem(tr("Все источники"), "")
        for k in SOURCE_KEYS:
            self.src.addItem(source_name(k), k)
        self.src.currentIndexChanged.connect(self.rebuild)
        filt.addWidget(self.search, 1)
        filt.addWidget(self.src)
        lay.addLayout(filt)

        self.status = _label("", "sub")
        lay.addWidget(self.status)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.host = QWidget()
        self.grid = QGridLayout(self.host)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(14)
        self.grid.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.scroll.setWidget(self.host)
        lay.addWidget(self.scroll, 1)

        self.empty = _label(tr("Список пуст. Нажмите «Пересканировать» или добавьте игру вручную.\n"
                               "Можно перетащить .exe, ярлык или папку прямо в это окно."), "sub", True)
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.empty)

        ctl.games_changed.connect(self.rebuild)
        self.status.setVisible(False)
        ctl.scan_progress.connect(self._progress)
        ctl.scan_state.connect(self._scan_state)
        self.rebuild()

    def _progress(self, t):
        self.status.setVisible(True)
        self.status.setText(tr("Сканирую: {item}", item=t))

    def _scan_state(self, on):
        self.scan_btn.setEnabled(not on)
        self.scan_btn.setText(tr("Сканирую…") if on else tr("Пересканировать"))
        if not on:
            self.status.setText("")
            self.status.setVisible(False)

    # --- диалоги ---
    def add_game_dialog(self):
        path, _ = QFileDialog.getOpenFileName(self, tr("Выберите exe игры"), "",
                                              tr("Программы (*.exe)") + (";;All files (*)" if os.name != "nt" else ""))
        if path:
            self.add_exe(path)

    def add_exe(self, path: str):
        default = os.path.splitext(os.path.basename(path))[0]
        ok, name = dlg.ask_text(self, tr("Название игры"), tr("Как назвать игру в списке?"), default)
        if ok:
            self.ctl.add_exe(path, name.strip() or default)
            self.ctl.toast.emit(tr("Добавлено: {name}", name=name.strip() or default))

    def add_folder_dialog(self):
        path = QFileDialog.getExistingDirectory(self, tr("Выберите папку с игрой или с играми"))
        if path:
            self.ctl.add_folder(path)

    # --- карточки ---
    def rebuild(self, *_):
        for c in self.cards.values():
            c.setParent(None)
            c.deleteLater()
        self.cards.clear()
        games = sorted(self.ctl.store.games.values(), key=lambda g: g.name.lower())
        total = len(games)
        q = self.search.text().strip().lower()
        src = self.src.currentData()
        shown = [g for g in games if (not q or q in g.name.lower()) and (not src or g.source == src)]
        for g in shown:
            c = GameCard(g)
            c.toggled.connect(self.ctl.set_enabled)
            c.removed.connect(self._remove)
            c.renamed.connect(self._rename)
            c.open_folder.connect(self._open_folder)
            c.profile_toggled.connect(self._toggle_profile)
            c.set_running(g.name in self._running)
            self.cards[g.id] = c
        self.count.setText(tr("Показано {shown} из {total}", shown=len(shown), total=total))
        self.empty.setVisible(total == 0)
        self.scroll.setVisible(total > 0)
        self._relayout()

    def _relayout(self):
        while self.grid.count():
            self.grid.takeAt(0)
        w = max(self.scroll.viewport().width(), GameCard.W)
        cols = max(1, (w + 14) // (GameCard.W + 14))
        for i, c in enumerate(self.cards.values()):
            self.grid.addWidget(c, i // cols, i % cols)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        QTimer.singleShot(0, self._relayout)

    def showEvent(self, e):
        super().showEvent(e)
        QTimer.singleShot(0, self._relayout)

    def set_running(self, labels: set[str]):
        if labels == self._running:
            return
        self._running = set(labels)
        for c in self.cards.values():
            c.set_running(c.game.name in self._running)

    def _remove(self, gid):
        g = self.ctl.store.games.get(gid)
        if g and dlg.confirm(self, tr("Удалить"),
                             tr("Убрать «{name}» из списка?\nСкан больше не будет её возвращать.", name=g.name),
                             tr("Убрать"), tr("Отмена")):
            self.ctl.remove_game(gid)

    def _toggle_profile(self, gid):
        g = self.ctl.store.games.get(gid)
        if g:
            self.ctl.set_profile(gid, "full" if g.profile == "light" else "light")

    def _rename(self, gid):
        g = self.ctl.store.games.get(gid)
        if g:
            ok, name = dlg.ask_text(self, tr("Переименовать"), tr("Название:"), g.name)
            if ok and name.strip():
                self.ctl.rename(gid, name)

    def _open_folder(self, gid):
        g = self.ctl.store.games.get(gid)
        if g and g.folder and os.path.isdir(g.folder):
            QDesktopServices.openUrl(QUrl.fromLocalFile(g.folder))


# ====================================================================== Исключения
class ExclusionsPage(QWidget):
    def __init__(self, ctl):
        super().__init__()
        self.ctl = ctl
        lay = _page_layout(self)
        lay.addWidget(_label(tr("Исключения"), "h1"))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        inner = QWidget()
        v = QVBoxLayout(inner)
        v.setContentsMargins(4, 4, 14, 8)
        v.setSpacing(16)
        scroll.setWidget(inner)
        lay.addWidget(scroll, 1)

        # --- лёгкие игры ---
        light = QFrame()
        light.setObjectName("panel")
        ll = QVBoxLayout(light)
        ll.setContentsMargins(18, 14, 18, 14)
        ll.setSpacing(8)
        ll.addWidget(_label(tr("Лёгкие игры"), "h2"))
        ll.addWidget(_label(tr("Запускаются в режиме энергосбережения, но процессор работает без лимита. "
                               "Подходит для Minecraft, Roblox и других игр, которым не нужна вся мощность видеокарты."),
                            "sub", True))
        self.light_list = QListWidget()
        self.light_list.setMinimumHeight(130)
        self.light_list.setToolTip(tr("Игры с профилем «лёгкая». Выберите и нажмите кнопку ниже, чтобы вернуть обычный режим"))
        ll.addWidget(self.light_list)
        back = QPushButton(tr("Вернуть в обычные игры"))
        back.setToolTip(tr("Для выбранной игры снова включится полный игровой режим"))
        back.clicked.connect(self._to_full)
        ll.addWidget(back, 0, Qt.AlignmentFlag.AlignLeft)
        v.addWidget(light)

        # --- игнорировать ---
        ign = QFrame()
        ign.setObjectName("panel")
        il = QVBoxLayout(ign)
        il.setContentsMargins(18, 14, 18, 14)
        il.setSpacing(8)
        il.addWidget(_label(tr("Не игры (игнорировать)"), "h2"))
        il.addWidget(_label(tr("Программы из этого списка никогда не считаются играми при определении по нагрузке "
                               "на GPU: браузеры, видеоплееры, рендеры и т. п. Игры из вкладки «Игры» важнее исключений."),
                            "sub", True))
        row = QHBoxLayout()
        self.edit = QLineEdit()
        self.edit.setPlaceholderText(tr("имя процесса, например blender.exe"))
        self.edit.setToolTip(tr("Имя exe-файла программы, которую не нужно считать игрой"))
        self.edit.returnPressed.connect(self.add)
        b = QPushButton(tr("Добавить"))
        b.setObjectName("primary")
        b.setToolTip(tr("Добавить программу в список игнорируемых"))
        b.clicked.connect(self.add)
        row.addWidget(self.edit, 1)
        row.addWidget(b)
        il.addLayout(row)
        self.list = QListWidget()
        self.list.setMinimumHeight(200)
        self.list.setToolTip(tr("Программы, которые не включают игровой режим"))
        il.addWidget(self.list)
        rm = QPushButton(tr("Убрать выбранное"))
        rm.setToolTip(tr("Убрать выбранные программы из списка игнорируемых"))
        rm.clicked.connect(self.remove)
        il.addWidget(rm, 0, Qt.AlignmentFlag.AlignLeft)
        v.addWidget(ign)
        v.addStretch(1)

        ctl.games_changed.connect(self.refresh)
        self.refresh()

    def refresh(self, *_):
        self.list.clear()
        self.list.addItems(sorted(self.ctl.store.exclusions))
        self.light_list.clear()
        for g in sorted(self.ctl.store.games.values(), key=lambda g: g.name.lower()):
            if g.profile == "light":
                it = QListWidgetItem(g.name)
                it.setData(Qt.ItemDataRole.UserRole, g.id)
                it.setToolTip("\n".join(g.exes))
                self.light_list.addItem(it)

    def _to_full(self):
        for it in self.light_list.selectedItems():
            self.ctl.set_profile(it.data(Qt.ItemDataRole.UserRole), "full")
        self.refresh()

    def add(self):
        if self.edit.text().strip():
            self.ctl.store.add_exclusion(self.edit.text())
            self.edit.clear()
            self.refresh()

    def remove(self):
        for it in self.list.selectedItems():
            self.ctl.store.remove_exclusion(it.text())
        self.refresh()


# ====================================================================== Настройки
class SettingsPage(QWidget):
    theme_changed = Signal(str)
    backdrop_changed = Signal(str)
    language_changed = Signal(str)

    def __init__(self, ctl):
        super().__init__()
        self.ctl = ctl
        s = ctl.store.settings
        lay = _page_layout(self)
        lay.addWidget(_label(tr("Настройки"), "h1"))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        inner = QWidget()
        v = QVBoxLayout(inner)
        v.setSpacing(14)
        v.setContentsMargins(4, 4, 14, 8)
        scroll.setWidget(inner)
        lay.addWidget(scroll, 1)

        v.addWidget(self._section(tr("Лимит процессора (макс. состояние CPU)"), [
            (tr("Тихий режим, от сети, %"), self._spin(s, "quiet_cpu_ac", 5, 100, reapply=True),
             tr("Максимальная загрузка процессора в тихом режиме при питании от сети. 30% заметно снижает нагрев и шум")),
            (tr("Тихий режим, от батареи, %"), self._spin(s, "quiet_cpu_dc", 5, 100, reapply=True),
             tr("То же при работе от батареи")),
            (tr("Игровой режим, от сети, %"), self._spin(s, "game_cpu_ac", 5, 100, reapply=True),
             tr("Лимит процессора в игровом режиме и в режиме лёгкой игры при питании от сети. Обычно 100%")),
            (tr("Игровой режим, от батареи, %"), self._spin(s, "game_cpu_dc", 5, 100, reapply=True),
             tr("То же при работе от батареи")),
        ]))
        det = [
            (tr("Порог нагрузки 3D-движка GPU, %"), self._spin(s, "gpu_threshold", 5, 95),
             tr("Если программа грузит видеокарту сильнее этого значения, она считается игрой")),
            (tr("Держать порог, секунд"), self._spin(s, "gpu_hold_sec", 2, 120),
             tr("Сколько секунд нагрузка должна держаться выше порога, чтобы программа считалась игрой")),
            (tr("Пауза перед тихим режимом после закрытия игры, сек"), self._spin(s, "release_delay_sec", 0, 120),
             tr("Задержка перед возвратом в тихий режим. Защищает от переключений, если игра перезапускается")),
            (tr("Период опроса, сек"), self._spin(s, "poll_interval", 1, 10),
             tr("Как часто программа проверяет запущенные процессы")),
        ]
        v.addWidget(self._energy_section(s))
        sec = self._section(tr("Определение игр"), det)
        sec.layout().addWidget(_tip(self._check(s, "live_detect", tr("Ловить неизвестные игры по нагрузке на GPU")),
                                    tr("Если выключить, игровой режим включается только для игр из вашего списка")))
        sec.layout().addWidget(_tip(self._check(s, "ask_unknown", tr("Спрашивать, добавить ли пойманную игру в список")),
                                    tr("После определения игры по нагрузке программа предложит добавить её в список")))
        v.addWidget(sec)

        sys_box = self._section(tr("Система"), [])
        self.c_auto = _tip(QCheckBox(tr("Запускать вместе с Windows") if os.name == "nt" else tr("Запускать вместе с системой")),
                           tr("PlayBoosted будет стартовать при входе в систему, свёрнутым в трей"))
        self.c_auto.setChecked(autostart.is_autostart())
        self.c_auto.toggled.connect(self._autostart)
        self.c_wd = _tip(QCheckBox(tr("Автоперезапуск, если программа упала (задача планировщика, раз в 5 минут)") if os.name == "nt"
                                   else tr("Автоперезапуск, если программа упала (таймер systemd, раз в 5 минут)")),
                         tr("Создаёт задачу Windows, которая раз в 5 минут запускает программу, если она не работает")
                         if os.name == "nt" else
                         tr("Создаёт пользовательский таймер systemd, который раз в 5 минут запускает программу, если она не работает"))
        self.c_wd.setChecked(s.watchdog)
        self.c_wd.toggled.connect(self._watchdog)
        self.c_smart = _tip(QCheckBox(tr("Умный режим: программа сама решает, что включать")),
                            tr("Сама добавляет новые игры, запоминает разгон для каждой игры и снижает его при нагреве "
                               "или сбое драйвера, делает лёгкие игры тише, бережёт батарею, включает кулер на максимум "
                               "в жару. Если выключить, программа работает по-старому: только то, что вы выбрали сами"))
        self.c_smart.setChecked(s.smart)
        self.c_smart.toggled.connect(lambda on: self.ctl.engine.set_smart(on))
        sys_box.layout().addWidget(self.c_smart)
        sys_box.layout().addWidget(self.c_auto)
        sys_box.layout().addWidget(self.c_wd)
        sys_box.layout().addWidget(_tip(self._check(s, "restore_on_exit",
                                                    tr("При выходе вернуть обычное питание (Balanced, CPU 100%)")),
                                        tr("Чтобы после закрытия программы ноутбук не остался с лимитом процессора 30%")))
        sys_box.layout().addWidget(_tip(self._check(s, "tooltips", tr("Показывать всплывающие подсказки")),
                                        tr("Подсказки появляются через секунду после наведения мыши")))
        theme_row = QHBoxLayout()
        theme_row.addWidget(_label(tr("Тема")))
        self.theme = QComboBox()
        self.theme.setToolTip(tr("Светлое или тёмное оформление окна"))
        self.theme.addItem(tr("Светлая"), "light")
        self.theme.addItem(tr("Тёмная"), "dark")
        self.theme.setCurrentIndex(0 if s.theme == "light" else 1)
        self.theme.currentIndexChanged.connect(lambda: self.theme_changed.emit(self.theme.currentData()))
        theme_row.addWidget(self.theme)
        theme_row.addStretch(1)
        sys_box.layout().addLayout(theme_row)
        bd_row = QHBoxLayout()
        bd_row.addWidget(_label(tr("Эффект окна")))
        self.bd = QComboBox()
        self.bd.addItem(tr("Градиент (встроенный)"), "aurora")
        self.bd.addItem(tr("Acrylic (размытие)"), "acrylic")
        self.bd.addItem(tr("Mica (полупрозрачный)"), "mica")
        self.bd.addItem(tr("Выключен"), "off")
        self.bd.setCurrentIndex(max(0, self.bd.findData(s.backdrop)))
        from . import backdrop as _bd
        self.bd.setToolTip(tr("Фон окна. Acrylic и Mica работают только на Windows 11 версии 22H2 или новее"))
        if not _bd.supported():
            for i in range(self.bd.count()):
                if self.bd.itemData(i) in ("acrylic", "mica"):
                    self.bd.model().item(i).setEnabled(False)
        self.bd.currentIndexChanged.connect(lambda: self.backdrop_changed.emit(self.bd.currentData()))
        bd_row.addWidget(self.bd)
        bd_row.addStretch(1)
        sys_box.layout().addLayout(bd_row)
        lang_row = QHBoxLayout()
        lang_row.addWidget(_label(tr("Язык")))
        self.lang = QComboBox()
        self.lang.setToolTip(tr("Язык интерфейса. Применяется сразу, перезапуск не нужен"))
        self.lang.addItem(tr("Авто (как в системе)"), "auto")
        self.lang.addItem("Русский", "ru")
        self.lang.addItem("English", "en")
        self.lang.setCurrentIndex(max(0, self.lang.findData(s.language)))
        self.lang.currentIndexChanged.connect(lambda: self.language_changed.emit(self.lang.currentData()))
        lang_row.addWidget(self.lang)
        lang_row.addStretch(1)
        sys_box.layout().addLayout(lang_row)
        v.addWidget(sys_box)
        from ..config import APP_VERSION
        v.addWidget(_label(f"PlayBoosted {APP_VERSION}", "sub"))
        v.addStretch(1)

    def _energy_section(self, s):
        tariff = QDoubleSpinBox()
        tariff.setRange(0, 1_000_000)
        tariff.setDecimals(2)
        tariff.setValue(float(s.tariff))
        tariff.setFixedWidth(110)

        def set_tariff(x):
            s.tariff = float(x)
            self.ctl.store.save()
            self._energy_text()
        tariff.valueChanged.connect(set_tariff)
        cur = QLineEdit(s.currency)
        cur.setMaxLength(6)
        cur.setFixedWidth(110)
        cur.setPlaceholderText(tr("например ₸"))

        def set_cur(t):
            s.currency = t.strip()
            self.ctl.store.save()
            self._energy_text()
        cur.textChanged.connect(set_cur)
        sec = self._section(tr("Электричество"), [
            (tr("Тариф за 1 кВт·ч"), tariff, tr("Цена одного киловатт-часа по вашему счёту за свет. 0: показывать только кВт·ч")),
            (tr("Валюта"), cur, tr("Как подписывать сумму в оверлее и здесь: ₸, ₽, $, € или любое слово")),
        ])
        row = QHBoxLayout()
        self.energy_lbl = _label("", "sub", True)
        row.addWidget(self.energy_lbl, 1)
        reset = QPushButton(tr("Сбросить счётчик"))
        reset.setToolTip(tr("Обнулить накопленные кВт·ч и сумму. Отсчёт начнётся с сегодняшнего дня"))
        reset.clicked.connect(self._energy_reset)
        row.addWidget(reset)
        sec.layout().addLayout(row)
        note = _label(tr("От батареи считается по разряду батареи (точно). От сети это оценка: видеокарта, "
                         "процессор и средняя мощность остальной платформы. Счётчик идёт, пока запущена программа."), "sub", True)
        sec.layout().addWidget(note)
        self._energy_timer = QTimer(self)
        self._energy_timer.timeout.connect(self._energy_text)
        self._energy_timer.start(2000)
        self._energy_text()
        return sec

    def _energy_text(self):
        from ..energy import fmt_money
        e, s = self.ctl.energy, self.ctl.store.settings
        txt = tr("Накоплено с {since}: {kwh} кВт·ч", since=s.energy_since or "—", kwh=f"{e.total_wh / 1000:.3f}")
        if s.tariff > 0:
            txt += "  =  " + fmt_money(e.cost(), s.currency)
        if e.watts is not None:
            txt += "   " + tr("(сейчас {w} Вт)", w=("" if e.source == "battery" else "≈") + f"{e.watts:.0f}")
        self.energy_lbl.setText(txt)

    def _energy_reset(self):
        if dlg.confirm(self, tr("Сбросить счётчик"), tr("Обнулить накопленную энергию и сумму?"),
                       tr("Сбросить"), tr("Отмена")):
            self.ctl.energy.reset()
            self._energy_text()

    def _section(self, title, rows):
        f = QFrame()
        f.setObjectName("panel")
        l = QVBoxLayout(f)
        l.setContentsMargins(18, 14, 18, 16)
        l.setSpacing(10)
        l.addWidget(_label(title, "h2"))
        for text, widget, tip in rows:
            r = QHBoxLayout()
            r.addWidget(_label(text, tip=tip))
            r.addStretch(1)
            widget.setToolTip(tip)
            r.addWidget(widget)
            l.addLayout(r)
        return f

    def _spin(self, s, attr, lo, hi, reapply=False):
        val = getattr(s, attr)
        if isinstance(val, float):
            w = QDoubleSpinBox()
            w.setDecimals(0 if attr != "poll_interval" else 1)
        else:
            w = QSpinBox()
        w.setRange(lo, hi)
        w.setValue(val)
        w.setFixedWidth(110)

        def changed(x):
            setattr(s, attr, type(val)(x))
            self.ctl.store.save()
            if reapply:
                QTimer.singleShot(400, self.ctl.engine.reapply)
        w.valueChanged.connect(changed)
        return w

    def _check(self, s, attr, text):
        c = QCheckBox(text)
        c.setChecked(getattr(s, attr))

        def changed(x):
            setattr(s, attr, bool(x))
            self.ctl.store.save()
        c.toggled.connect(changed)
        return c

    def _autostart(self, on):
        ok = autostart.set_autostart(on)
        self.ctl.store.settings.autostart = on and ok
        self.ctl.store.save()
        if not ok:
            self.ctl.toast.emit(tr("Автозапуск доступен только в Windows") if not sys.platform.startswith(("win", "linux"))
                                else tr("Не удалось изменить автозапуск"))
            self.c_auto.blockSignals(True)
            self.c_auto.setChecked(False)
            self.c_auto.blockSignals(False)

    def _watchdog(self, on):
        ok = autostart.set_watchdog(on)
        self.ctl.store.settings.watchdog = on and ok
        self.ctl.store.save()
        if not ok and on:
            self.ctl.toast.emit(tr("Не удалось создать задачу планировщика"))
            self.c_wd.blockSignals(True)
            self.c_wd.setChecked(False)
            self.c_wd.blockSignals(False)

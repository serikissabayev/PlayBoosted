"""Вкладка «Мышь»: антидребезг кнопок."""
from __future__ import annotations

import time

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QCheckBox, QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                             QPushButton, QScrollArea, QSpinBox, QVBoxLayout, QWidget)

from ..i18n import tr
from ..mouse import button_name
from .pages import _label, _page_layout

SUSPECT_MS = 40   # интервал меньше этого в режиме проверки считаем подозрительным


class MousePage(QWidget):
    def __init__(self, ctl):
        super().__init__()
        self.ctl = ctl
        self.m = ctl.mouse
        s = ctl.store.settings
        self._seq_shown = -1
        lay = _page_layout(self)
        lay.addWidget(_label(tr("Мышь: антидребезг"), "h1"))
        lay.addWidget(_label(
            tr("Если кнопка износилась и один клик превращается в двойной, фильтр глушит лишний сигнал, "
               "пришедший быстрее порога. Первый клик проходит сразу, без задержки. Настоящий двойной клик "
               "(обычно 80–150 мс между нажатиями) не затрагивается."), "sub", True))

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        inner = QWidget()
        v = QVBoxLayout(inner)
        v.setContentsMargins(0, 0, 8, 0)
        v.setSpacing(16)
        scroll.setWidget(inner)
        lay.addWidget(scroll, 1)

        # --- включение ---
        top = QFrame()
        top.setObjectName("panel")
        tl = QVBoxLayout(top)
        tl.setContentsMargins(18, 14, 18, 14)
        tl.setSpacing(8)
        self.chk = QCheckBox(tr("Включить фильтр дребезга мыши"))
        self.chk.setChecked(s.mouse_enabled)
        self.chk.setToolTip(tr("Включает фильтр: лишние быстрые нажатия кнопок будут отбрасываться"))
        self.chk.toggled.connect(self._enabled)
        tl.addWidget(self.chk)
        self.status = _label("", "sub", True)
        tl.addWidget(self.status)
        self.pause = QCheckBox(tr("Выключать фильтр, пока запущена игра (безопаснее для античитов)"))
        self.pause.setChecked(s.mouse_pause_in_games)
        self.pause.setToolTip(tr("Во время игры фильтр отключается, чтобы не конфликтовать с защитой от читов"))
        self.pause.toggled.connect(self._pause)
        tl.addWidget(self.pause)
        v.addWidget(top)

        # --- пороги ---
        thr = QFrame()
        thr.setObjectName("panel")
        gl = QVBoxLayout(thr)
        gl.setContentsMargins(18, 14, 18, 14)
        gl.setSpacing(10)
        gl.addWidget(_label(tr("Порог для каждой кнопки (0 = не фильтровать)"), "h2"))
        self.spins = {}
        for key in ("left", "right", "middle"):
            row = QHBoxLayout()
            row.addWidget(_label(tr("{btn} кнопка", btn=button_name(key))))
            row.addStretch(1)
            sp = QSpinBox()
            sp.setRange(0, 300)
            sp.setSuffix(tr(" мс"))
            sp.setValue(getattr(s, f"mouse_{key}_ms"))
            sp.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
            sp.setFixedWidth(110)
            sp.setMinimumHeight(36)
            sp.valueChanged.connect(lambda v, k=key: self._thr(k, v))
            sp.setToolTip(tr("Нажатия, пришедшие быстрее этого времени после предыдущего, считаются дребезгом. 0 = выключено"))
            self.spins[key] = sp
            row.addWidget(sp)
            gl.addLayout(row)
        self.stats = _label("", "sub")
        gl.addWidget(self.stats)
        v.addWidget(thr)

        # --- проверка ---
        test = QFrame()
        test.setObjectName("panel")
        vl = QVBoxLayout(test)
        vl.setContentsMargins(18, 14, 18, 14)
        vl.setSpacing(8)
        head = QHBoxLayout()
        head.addWidget(_label(tr("Проверка мыши"), "h2"))
        head.addStretch(1)
        self.test_btn = QPushButton(tr("Начать проверку"))
        self.test_btn.setCheckable(True)
        self.test_btn.setToolTip(tr("Показывает интервалы между кликами, чтобы подобрать порог"))
        self.test_btn.toggled.connect(self._monitor)
        clr = QPushButton(tr("Очистить"))
        clr.setToolTip(tr("Очистить список событий"))
        clr.clicked.connect(self._clear)
        head.addWidget(self.test_btn)
        head.addWidget(clr)
        vl.addLayout(head)
        vl.addWidget(_label(
            tr("Нажми «Начать проверку» и покликай одной кнопкой. Интервал меньше 30–40 мс между кликами у "
               "здоровой мыши не бывает, это и есть дребезг. Подбери порог чуть больше самого длинного "
               "дребезга, но заметно меньше обычного двойного клика."), "sub", True))
        self.min_lbl = _label("", "h2")
        vl.addWidget(self.min_lbl)
        self.list = QListWidget()
        self.list.setMinimumHeight(220)
        vl.addWidget(self.list, 1)
        v.addWidget(test)
        v.addStretch(1)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(400)
        self.refresh()

    # ------------------------------------------------------------ действия
    def _enabled(self, on):
        self.ctl.store.settings.mouse_enabled = on
        self.ctl.store.save()
        self.m.sync()
        self.refresh()

    def _pause(self, on):
        self.ctl.store.settings.mouse_pause_in_games = on
        self.ctl.store.save()

    def _thr(self, key, v):
        setattr(self.ctl.store.settings, f"mouse_{key}_ms", int(v))
        self.ctl.store.save()

    def _monitor(self, on):
        self.test_btn.setText(tr("Остановить проверку") if on else tr("Начать проверку"))
        self.m.monitor = on
        self.m.sync()
        self.refresh()

    def _clear(self):
        self.m.clear_events()
        self._seq_shown = -1
        self.refresh()

    def hideEvent(self, e):          # ушли со страницы или окно спрятали в трей, проверка не нужна
        super().hideEvent(e)
        if self.test_btn.isChecked():
            self.test_btn.setChecked(False)

    # ------------------------------------------------------------ отображение
    def refresh(self):
        m, s = self.m, self.ctl.store.settings
        if s.mouse_enabled or m.monitor:
            m.sync()
        self.status.setText(tr("Состояние: {s}", s=m.status))
        self.stats.setText(tr("Заблокировано дребезга: сегодня {today}, всего {total}", today=m.blocked_today(), total=s.mouse_blocked_total))
        self.min_lbl.setText("" if m.min_interval is None
                             else tr("Самый короткий интервал между кликами: {ms} мс", ms=m.min_interval))
        if m.seq == self._seq_shown:
            return
        self._seq_shown = m.seq
        self.list.clear()
        for ev in reversed(list(m.events)[-60:]):
            name = button_name(ev.btn)
            iv = tr("первый клик") if ev.interval is None else tr("интервал {ms} мс", ms=ev.interval)
            suspicious = ev.interval is not None and ev.interval < max(SUSPECT_MS, m.threshold(ev.btn))
            if ev.blocked:
                verdict, color = tr("ЗАБЛОКИРОВАН (дребезг)"), "#d64545"
            elif suspicious:
                verdict, color = tr("пропущен, похоже на дребезг"), "#d98a1b"
            else:
                verdict, color = tr("пропущен"), None
            it = QListWidgetItem(f"{time.strftime('%H:%M:%S', time.localtime(ev.ts))}   {name}   {iv}   →   {verdict}")
            if color:
                it.setForeground(QColor(color))
            self.list.addItem(it)

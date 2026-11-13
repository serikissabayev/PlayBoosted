"""Блок «Запущенные программы» на Главной: что считать игрой, лёгкой игрой или не игрой, в один клик."""
from __future__ import annotations

import os

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QLineEdit, QProgressBar, QPushButton, QScrollArea,
                             QVBoxLayout, QWidget)

from ..i18n import tr
from . import pick_dialog as dlg

MAX_ROWS = 10


def state_of(store, name: str) -> tuple[str, bool]:
    """('ignored'|'full'|'light'|'none', есть ли игра, добавленная вручную)."""
    if store.is_excluded(name):
        return "ignored", False
    games = store.games_for_exe(name)
    if not games:
        return "none", False
    manual = any(g.source == "manual" for g in games)
    return ("light" if all(g.profile == "light" for g in games) else "full"), manual


def buttons_for(state: str, manual: bool) -> list[str]:
    """Какие кнопки показать. reset («Вернуть») есть только там, где есть что отменять."""
    if state == "none":
        return ["game", "light", "ignore"]
    if state == "full":
        return ["light", "ignore"] + (["reset"] if manual else [])
    if state == "light":
        return ["game", "ignore", "reset"]
    return ["reset"]          # ignored


class Row(QFrame):
    def __init__(self, panel, entry):
        super().__init__()
        self.panel, self.entry = panel, entry
        self.setObjectName("runRow")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(14)
        col = QVBoxLayout()
        col.setSpacing(1)
        head = QHBoxLayout()
        head.setSpacing(8)
        self.name = QLabel(entry["name"])
        self.name.setObjectName("h2")
        self.badge = QLabel()
        head.addWidget(self.name)
        head.addWidget(self.badge)
        head.addStretch(1)
        col.addLayout(head)
        self.path = QLabel(entry["exe"] or tr("путь скрыт"))
        self.path.setObjectName("sub")
        self.path.setToolTip(entry["exe"] or entry["name"])
        col.addWidget(self.path)
        lay.addLayout(col, 1)
        gcol = QVBoxLayout()
        gcol.setSpacing(2)
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setTextVisible(False)
        self.bar.setFixedWidth(110)
        self.gpu = QLabel()
        self.gpu.setObjectName("sub")
        self.gpu.setAlignment(Qt.AlignmentFlag.AlignRight)
        gcol.addWidget(self.bar)
        gcol.addWidget(self.gpu)
        lay.addLayout(gcol)
        self.btn_box = QHBoxLayout()
        self.btn_box.setSpacing(8)
        lay.addLayout(self.btn_box)
        self._state = None
        self.update_entry(entry)

    def update_entry(self, e):
        self.entry = e
        self.bar.setValue(int(e["gpu"]))
        self.gpu.setText(tr("GPU {u}%", u=f"{e['gpu']:.0f}"))
        st = (e["state"], e["manual"])
        if st == self._state:
            return
        self._state = st
        state, manual = st
        names = {"full": ("badgeGame", tr("игра")), "light": ("badgeLight", tr("лёгкая")),
                 "ignored": ("badgeIgnore", tr("игнорируется"))}
        if state in names:
            self.badge.setObjectName(names[state][0])
            self.badge.setText(names[state][1])
            self.badge.setVisible(True)
            self.badge.style().unpolish(self.badge)
            self.badge.style().polish(self.badge)
        else:
            self.badge.setVisible(False)
        while self.btn_box.count():
            w = self.btn_box.takeAt(0).widget()
            if w:
                w.deleteLater()
        specs = {
            "game": ("actGame", tr("Игра"), tr("Полный игровой режим: максимальная производительность")),
            "light": ("actLight", tr("Лёгкая игра"),
                      tr("Minecraft, Roblox и подобные: энергосбережение, но процессор без лимита")),
            "ignore": ("actIgnore", tr("Не игра"), tr("Программа никогда не включит игровой режим")),
            "reset": ("actReset", tr("Вернуть"),
                      tr("Отменить выбор: программа снова определяется автоматически")),
        }
        for key in buttons_for(state, manual):
            obj, text, tip = specs[key]
            b = QPushButton(text)
            b.setObjectName(obj)
            b.setToolTip(tip)
            b.clicked.connect(lambda _=False, k=key: self.panel.act(k, self.entry))
            self.btn_box.addWidget(b)


class RunningPanel(QWidget):
    expanded_changed = Signal(bool)

    def __init__(self, ctl):
        super().__init__()
        self.ctl = ctl
        self.rows: dict[str, Row] = {}
        self._keys: list[str] = []
        self._expanded = False
        self._had_active_game = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        head = QHBoxLayout()
        col = QVBoxLayout()
        col.setSpacing(0)
        t = QLabel(tr("Запущенные программы"))
        t.setObjectName("h2")
        t.setToolTip(tr("Что сейчас работает на ПК. Выберите, как считать каждую программу"))
        s = QLabel(tr("Выберите, что считать игрой. Изменения действуют сразу."))
        s.setObjectName("sub")
        col.addWidget(t)
        col.addWidget(s)
        head.addLayout(col, 1)
        self.search = QLineEdit()
        self.search.setPlaceholderText(tr("Поиск по названию…"))
        self.search.setToolTip(tr("Найти среди всех запущенных программ"))
        self.search.setFixedWidth(220)
        self.search.textChanged.connect(lambda *_: self.refresh(force=True))
        head.addWidget(self.search)
        self.toggle_btn = QPushButton("▾")
        self.toggle_btn.setObjectName("icon")
        self.toggle_btn.setToolTip(tr("Показать / скрыть запущенные программы"))
        self.toggle_btn.clicked.connect(self._toggle_expanded)
        head.addWidget(self.toggle_btn)
        lay.addLayout(head)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setMinimumHeight(96)
        host = QWidget()
        self.vbox = QVBoxLayout(host)
        self.vbox.setContentsMargins(0, 0, 8, 0)
        self.vbox.setSpacing(8)
        self.vbox.addStretch(1)
        self.scroll.setWidget(host)
        self.empty = QLabel(tr("Нет подходящих программ"))
        self.empty.setObjectName("sub")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.scroll, 1)
        lay.addWidget(self.empty)
        self.empty.hide()
        self._apply_expanded()
        ctl.games_changed.connect(lambda *_: self.refresh(force=True))

    def _toggle_expanded(self):
        self._set_expanded(not self._expanded)

    def _set_expanded(self, expanded: bool):
        if self._expanded == expanded:
            return
        self._expanded = expanded
        self._apply_expanded()
        self.expanded_changed.emit(expanded)

    def _apply_expanded(self):
        self.toggle_btn.setText("▴" if self._expanded else "▾")
        self.search.setVisible(self._expanded)
        self.scroll.setVisible(self._expanded and bool(self._keys))
        self.empty.setVisible(self._expanded and not self._keys)

    # --- данные ---
    def _entries(self) -> list[dict]:
        store = self.ctl.store
        out = []
        for c in self.ctl.engine.candidates():
            state, manual = state_of(store, c["name"])
            out.append({"key": (c["exe"] or c["name"]).lower(), "name": c["name"], "exe": c["exe"],
                        "gpu": c["gpu"], "state": state, "manual": manual})
        return out

    def refresh(self, force: bool = False):
        entries = {e["key"]: e for e in self._entries()}
        has_active_game = any(e["state"] in ("full", "light") for e in entries.values())
        if has_active_game and not self._had_active_game:
            self._set_expanded(False)
        self._had_active_game = has_active_game
        q = self.search.text().strip().lower()
        if q:
            keys = sorted((k for k, e in entries.items() if q in e["name"].lower() or q in (e["exe"] or "").lower()),
                          key=lambda k: -entries[k]["gpu"])[:30]
        else:
            marked = [k for k, e in entries.items() if e["state"] != "none"]
            hot = sorted((k for k, e in entries.items() if e["state"] == "none" and e["gpu"] >= 3),
                         key=lambda k: -entries[k]["gpu"])
            keys = marked + [k for k in hot if k not in marked]
            if len(keys) < MAX_ROWS:       # добираем самыми «шумными» из остальных
                rest = sorted((k for k in entries if k not in keys), key=lambda k: -entries[k]["gpu"])
                keys += rest[:MAX_ROWS - len(keys)]
            keys = keys[:max(MAX_ROWS, len(marked))]
        if force or set(keys) != set(self._keys):
            self._rebuild(keys, entries)
        else:                                  # состав тот же: обновляем цифры на месте, порядок не прыгает
            for k in self._keys:
                if k in entries:
                    self.rows[k].update_entry(entries[k])

    def _rebuild(self, keys, entries):
        for k in list(self.rows):
            if k not in keys:
                self.rows.pop(k).deleteLater()
        for k in keys:
            if k in self.rows:
                self.rows[k].update_entry(entries[k])
            else:
                self.rows[k] = Row(self, entries[k])
        while self.vbox.count():
            self.vbox.takeAt(0)
        for k in keys:
            self.vbox.addWidget(self.rows[k])
        self.vbox.addStretch(1)
        self._keys = list(keys)
        self.empty.setVisible(self._expanded and not keys)
        self.scroll.setVisible(self._expanded and bool(keys))

    # --- действия ---
    def act(self, key: str, e: dict):
        ctl, name, exe = self.ctl, e["name"], e["exe"]
        stem = os.path.splitext(name)[0]
        if key == "game":
            ctl.store.remove_exclusion(name)
            if ctl.store.games_for_exe(name):
                ctl.store.set_profile_by_exe(name, "full")
                ctl.games_changed.emit()
                ctl.engine.refresh_now()
            else:
                ctl.add_running(name, exe, stem)
            ctl.toast.emit(tr("Добавлено: {name}", name=stem))
        elif key == "light":
            ctl.mark_light(name, exe, stem)
            ctl.toast.emit(tr("{name}: лёгкая игра (энергосбережение, CPU без лимита)", name=name))
        elif key == "ignore":
            if name.lower() in ("java.exe", "javaw.exe") and not dlg.confirm(
                    self, tr("Внимание"),
                    tr("{name} запускает много разных Java-программ, в том числе Minecraft. "
                       "Игнорирование затронет их все. Лучше выбрать «Лёгкая игра». Продолжить?", name=name),
                    tr("Всё равно игнорировать"), tr("Отмена")):
                return
            removed = [g.name for g in ctl.store.games_for_exe(name)]
            if removed and not dlg.confirm(self, tr("Игнорировать"),
                                           tr("Из списка игр будут убраны: {games}.", games=", ".join(removed)),
                                           tr("Игнорировать"), tr("Отмена")):
                return
            ctl.ignore_process(name)
            ctl.toast.emit(tr("{name} добавлен в исключения", name=name))
        elif key == "reset":
            ctl.reset_process(name)
            ctl.toast.emit(tr("{name}: возвращено в автоматический режим", name=name))
        self.refresh(force=True)

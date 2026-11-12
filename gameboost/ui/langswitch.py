"""Быстрое переключение языка интерфейса: коротко нажать Shift+Alt (обе клавиши, без других клавиш между ними).
Работает, когда окно программы в фокусе. Сама логика не зависит от Qt, её проверяют тесты."""
from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt, Signal

MODS = {Qt.Key.Key_Shift, Qt.Key.Key_Alt, Qt.Key.Key_AltGr, Qt.Key.Key_Meta}
SHIFT = {Qt.Key.Key_Shift}
ALT = {Qt.Key.Key_Alt, Qt.Key.Key_AltGr}


class ChordDetector:
    """Срабатывает при отпускании Shift+Alt, если за время удержания не нажимали других клавиш."""

    def __init__(self):
        self.down: set = set()
        self.both = False
        self.dirty = False
        self.fired = False

    def press(self, key) -> None:
        if key in SHIFT | ALT:
            self.down.add(key)
            if self.down & SHIFT and self.down & ALT:
                self.both = True
        else:
            self.dirty = True

    def release(self, key) -> bool:
        if key not in SHIFT | ALT:
            return False
        fire = self.both and not self.dirty and not self.fired
        if fire:
            self.fired = True
        self.down.discard(key)
        if not self.down:
            self.both = self.dirty = self.fired = False
        return fire


class LangSwitchFilter(QObject):
    triggered = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._d = ChordDetector()

    def eventFilter(self, obj, ev):
        t = ev.type()
        if t in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease) and not ev.isAutoRepeat():
            if t == QEvent.Type.KeyPress:
                self._d.press(ev.key())
            elif self._d.release(ev.key()):
                self.triggered.emit()
        elif t == QEvent.Type.WindowDeactivate:
            self._d = ChordDetector()
        return False

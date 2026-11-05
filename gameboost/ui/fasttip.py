"""Мгновенные подсказки: показываем toolTip сразу при наведении, без стандартной задержки Qt (около 0,7 с)."""
from __future__ import annotations

from PyQt6.QtCore import QEvent, QObject
from PyQt6.QtGui import QCursor
from PyQt6.QtWidgets import QToolTip, QWidget


class InstantTips(QObject):
    def eventFilter(self, obj, ev):  # noqa: N802 (имя задано Qt)
        if ev.type() == QEvent.Type.Enter and isinstance(obj, QWidget):
            w = obj
            while w is not None and not w.toolTip():     # у вложенных элементов берём подсказку родителя
                w = w.parentWidget()
            if w is not None:
                QToolTip.showText(QCursor.pos(), w.toolTip(), w)
        return False

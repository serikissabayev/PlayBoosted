"""Delayed rounded tooltips: show smooth-cornered toolTip after 1 second of hovering."""
from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QPoint, QTimer, Qt
from PySide6.QtGui import QCursor, QGuiApplication
from PySide6.QtWidgets import QLabel, QWidget


class _SmoothTip(QLabel):
    def __init__(self):
        super().__init__(
            None,
            Qt.WindowType.ToolTip
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint,
        )
        self.setObjectName("smoothTip")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setWordWrap(True)
        self.setMaximumWidth(320)


class InstantTips(QObject):
    def __init__(self, parent=None, delay_ms: int = 1000):
        super().__init__(parent)
        self._delay_ms = delay_ms
        self._target: QWidget | None = None
        self._tip: _SmoothTip | None = None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._show)

    def _ensure_tip(self) -> _SmoothTip:
        if self._tip is None:
            self._tip = _SmoothTip()
        return self._tip

    def _hide_tip(self):
        if self._tip is not None:
            self._tip.hide()

    def _show(self):
        w = self._target
        try:
            if w is not None and w.isVisible() and w.underMouse() and w.toolTip():
                tip = self._ensure_tip()
                tip.setText(w.toolTip())
                tip.adjustSize()
                pos = QCursor.pos() + QPoint(14, 18)
                scr = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
                if scr is not None:
                    geo = scr.availableGeometry()
                    if pos.x() + tip.width() > geo.right() - 8:
                        pos.setX(max(geo.left() + 8, QCursor.pos().x() - tip.width() - 10))
                    if pos.y() + tip.height() > geo.bottom() - 8:
                        pos.setY(max(geo.top() + 8, QCursor.pos().y() - tip.height() - 10))
                tip.move(pos)
                tip.createWinId()
                if tip.windowHandle() is not None and w.window().windowHandle() is not None:
                    tip.windowHandle().setTransientParent(w.window().windowHandle())
                tip.show()
        except RuntimeError:
            self._target = None

    def eventFilter(self, obj, ev):  # noqa: N802 (Qt method name)
        t = ev.type()
        if t == QEvent.Type.Enter and isinstance(obj, QWidget):
            w = obj
            while w is not None and not w.toolTip():
                w = w.parentWidget()
            if w is not None:
                self._target = w
                self._timer.start(self._delay_ms)
            else:
                self._timer.stop()
                self._target = None
                self._hide_tip()
        elif t in (QEvent.Type.Leave, QEvent.Type.MouseButtonPress, QEvent.Type.Hide):
            if obj is self._target or t == QEvent.Type.MouseButtonPress:
                self._timer.stop()
                self._target = None
                self._hide_tip()
        return False

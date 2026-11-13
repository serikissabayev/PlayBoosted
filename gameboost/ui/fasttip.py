"""Delayed rounded tooltips: show smooth-cornered toolTip after 1 second of hovering."""
from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QPoint, QTimer, Qt
from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QCursor, QGuiApplication, QPainter, QPainterPath, QPen, QRegion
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
        self.setContentsMargins(12, 7, 12, 7)
        self.dark = False

    COLORS = {False: ("#f3f3f5", "#b6bcc8", "#0f172a"), True: ("#2b2b30", "#565b68", "#f1f5f9")}   # фон, рамка, текст

    def set_dark(self, dark: bool):
        self.dark = bool(dark)
        self.setStyleSheet(f"QLabel#smoothTip {{ background: transparent; border: none; padding: 0; "
                           f"color: {self.COLORS[self.dark][2]}; font-size: 12.5px; }}")

    def paintEvent(self, ev):  # noqa: N802
        """Фон и рамку рисуем сами: таблица стилей на прозрачном окне верхнего уровня их не закрашивает."""
        bg, border, _ = self.COLORS[self.dark]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(QColor(border), 1))
        p.setBrush(QColor(bg))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 10, 10)
        p.end()
        super().paintEvent(ev)


class InstantTips(QObject):
    def __init__(self, parent=None, delay_ms: int = 1000, enabled=None, dark=None):
        super().__init__(parent)
        self._dark = dark                       # функция без аргументов: тёмная ли тема сейчас
        self._delay_ms = delay_ms
        self._enabled = enabled                 # функция без аргументов: показывать ли подсказки (настройка)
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
                text = w.toolTip()
                tip.set_dark(bool(self._dark()) if self._dark is not None else False)
                tip.setText(text)
                # короткая подсказка в одну строку, длинная переносится по ширине 340 (иначе Qt сжимает её в узкий столбик)
                one_line = max(tip.fontMetrics().horizontalAdvance(ln) for ln in text.split("\n")) + 30
                tip.setWordWrap(one_line > 340)
                tip.setMinimumSize(0, 0)
                tip.setMaximumSize(16777215, 16777215)
                if one_line > 340:
                    tip.setFixedWidth(340)
                    tip.setFixedHeight(tip.heightForWidth(340))
                else:
                    tip.setFixedSize(tip.sizeHint())
                path = QPainterPath()            # обрезаем углы окна: без этого на части систем виден серый прямоугольник
                path.addRoundedRect(0, 0, tip.width(), tip.height(), 10, 10)
                tip.setMask(QRegion(path.toFillPolygon().toPolygon()))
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
        if t == QEvent.Type.ToolTip:
            return True                          # системную подсказку глушим: иначе она вылезает второй поверх нашей
        on = True if self._enabled is None else bool(self._enabled())
        if t == QEvent.Type.Enter and isinstance(obj, QWidget) and not on:
            self._timer.stop()
            self._target = None
            self._hide_tip()
        elif t == QEvent.Type.Enter and isinstance(obj, QWidget):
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
        elif t in (QEvent.Type.Leave, QEvent.Type.MouseButtonPress, QEvent.Type.Hide, QEvent.Type.Wheel,
                   QEvent.Type.KeyPress, QEvent.Type.WindowDeactivate, QEvent.Type.ApplicationDeactivate):
            if obj is self._target or t not in (QEvent.Type.Leave, QEvent.Type.Hide):
                self._timer.stop()
                self._target = None
                self._hide_tip()
        return False

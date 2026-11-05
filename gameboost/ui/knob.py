"""Крутилка разгона GPU: 4 точки уровня сверху (Low, Medium, High, Critical) и ручка с риской."""
from __future__ import annotations

import math

from PyQt6.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QPainter, QPen
from PyQt6.QtWidgets import QWidget

# углы от вертикали (по часовой): положение «выкл» и четыре уровня
ANGLES = [-118.0, -57.0, -19.0, 19.0, 57.0]
COLORS = ["#6fae6a", "#c9ae4d", "#d08a4a", "#c76a64"]       # приглушённые: зелёный, жёлтый, оранжевый, красный


class OcKnob(QWidget):
    level_requested = pyqtSignal(int)          # 0..4, пользователь повернул ручку
    locked_clicked = pyqtSignal()              # нажали, когда ручка неактивна (не тот режим)

    def __init__(self):
        super().__init__()
        self.setFixedSize(92, 92)
        self._level = 0
        self._dark = True
        self._active = True
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_level(self, level: int):
        if level != self._level:
            self._level = level
            self.update()

    def set_dark(self, dark: bool):
        self._dark = dark
        self.update()

    def set_active(self, on: bool):
        """Неактивная ручка рисуется тусклой, но клик по ней сообщает locked_clicked (подсказка про режим)."""
        if on != self._active:
            self._active = on
            self.update()

    def is_active(self) -> bool:
        return self._active

    # --- геометрия
    def _center(self) -> QPointF:
        return QPointF(self.width() / 2, self.height() / 2 + 6)

    @staticmethod
    def _pt(c: QPointF, r: float, ang: float) -> QPointF:
        a = math.radians(ang)
        return QPointF(c.x() + r * math.sin(a), c.y() - r * math.cos(a))

    def level_at(self, pos: QPointF) -> int:
        c = self._center()
        ang = math.degrees(math.atan2(pos.x() - c.x(), -(pos.y() - c.y())))      # 0 = вверх, по часовой
        return min(range(5), key=lambda i: abs(((ang - ANGLES[i]) + 180) % 360 - 180))

    # --- события
    def mousePressEvent(self, e):                # noqa: N802
        if self._active:
            self.level_requested.emit(self.level_at(e.position()))
        else:
            self.locked_clicked.emit()

    def mouseMoveEvent(self, e):                 # noqa: N802
        if self._active and e.buttons() & Qt.MouseButton.LeftButton:
            lv = self.level_at(e.position())
            if lv != self._level and lv < 4:        # на Critical перетаскиванием не попасть: только осознанный клик
                self.level_requested.emit(lv)

    def wheelEvent(self, e):                     # noqa: N802
        if not self._active:
            self.locked_clicked.emit()
            return
        if True:
            step = 1 if e.angleDelta().y() > 0 else -1
            self.level_requested.emit(max(0, min(4, self._level + step)))

    # --- рисование
    def paintEvent(self, e):                     # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        on = self._active
        c = self._center()
        fg = QColor(255, 255, 255) if self._dark else QColor(20, 20, 20)
        base = QColor(fg)
        base.setAlpha(60 if on else 28)
        # точки уровней
        for i in range(1, 5):
            pt = self._pt(c, 37, ANGLES[i])
            lit = on and self._level >= i
            col = QColor(COLORS[i - 1]) if lit else QColor(base)
            if not on:
                col = QColor(base)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(col)
            p.drawEllipse(pt, 4.2, 4.2)
        # подпись OFF у положения «выкл»
        f = QFont(self.font())
        f.setPixelSize(10)
        f.setBold(True)
        p.setFont(f)
        tc = QColor(fg)
        tc.setAlpha((230 if self._level == 0 else 120) if on else 50)
        p.setPen(tc)
        p.drawText(QRectF(0, self.height() - 17, 38, 14), Qt.AlignmentFlag.AlignCenter, "OFF")
        # корпус ручки
        r = 25.0
        body = QColor(fg)
        body.setAlpha(34 if on else 16)
        p.setBrush(body)
        edge = QColor(fg)
        edge.setAlpha(110 if on else 45)
        p.setPen(QPen(edge, 1.4))
        p.drawEllipse(c, r, r)
        # риска
        a = ANGLES[self._level]
        mark = QColor(COLORS[self._level - 1]) if (on and self._level) else QColor(fg)
        if not (on and self._level):
            mark.setAlpha(190 if on else 70)
        p.setPen(QPen(mark, 3.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(self._pt(c, 8, a), self._pt(c, r - 4, a))
        p.end()

"""Крутилки: разгон GPU (OFF + Low, Medium, High, Critical) и кулер (AUTO + Low, Medium, Max). Ручка с риской."""
from __future__ import annotations

from pathlib import Path
import math

from PySide6.QtCore import QPointF, QRectF, QTimer, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QConicalGradient, QFont, QLinearGradient, QPainter, QPen, QPixmap, QRadialGradient
from PySide6.QtWidgets import QWidget

# углы от вертикали (по часовой): положение «выкл» и четыре уровня
ANGLES = [-118.0, -57.0, -19.0, 19.0, 57.0]
COLORS = ["#10b981", "#f59e0b", "#f97316", "#f43f5e"]       # emerald, amber, orange, crimson
FAN_ANGLES = [-118.0, -45.0, 6.0, 57.0]
FAN_COLORS = ["#38bdf8", "#3b82f6", "#a855f7"]               # голубой, синий, фиолетовый


class OcKnob(QWidget):
    level_requested = Signal(int)          # 0..4, пользователь повернул ручку
    locked_clicked = Signal()              # нажали, когда ручка неактивна (не тот режим)

    def __init__(self, angles=None, colors=None, zero_text: str = "OFF", title: str = "", confirm_last: bool = True):
        super().__init__()
        self.angles = list(angles or ANGLES)
        self.colors = list(colors or COLORS)
        self.max_level = len(self.angles) - 1
        self.zero_text = zero_text
        self.title = title
        self.confirm_last = confirm_last        # на последнее положение перетаскиванием не попасть (Critical)
        self.disabled_levels: set[int] = set()  # недоступные положения (например, у HP только Авто и Максимум)
        self.setFixedSize(92, 92)
        self._level = 0
        self._dark = True
        self._active = True
        self._phase = 0.0
        self._cap_pm: QPixmap | None = None
        cap_path = Path(__file__).with_name("assets") / "oc_knob_cap.png"
        if cap_path.exists():
            pm = QPixmap(str(cap_path))
            if not pm.isNull():
                self._cap_pm = pm
        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(35)
        self._anim_timer.timeout.connect(self._tick_anim)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def _sync_anim(self):
        if self._active and self._level > 0:
            if not self._anim_timer.isActive():
                self._anim_timer.start()
        else:
            self._anim_timer.stop()

    def _tick_anim(self):
        speed = 0.06 + 0.04 * self._level
        self._phase = (self._phase + speed) % (math.tau)
        self.update()

    def set_level(self, level: int):
        if level != self._level:
            self._level = level
            self._sync_anim()
            self.update()

    def set_dark(self, dark: bool):
        self._dark = dark
        self.update()

    def set_active(self, on: bool):
        """Неактивная ручка рисуется тусклой, но клик по ней сообщает locked_clicked (подсказка про режим)."""
        if on != self._active:
            self._active = on
            self._sync_anim()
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
        return min(range(len(self.angles)), key=lambda i: abs(((ang - self.angles[i]) + 180) % 360 - 180))

    def _allowed(self, lv: int) -> bool:
        return lv not in self.disabled_levels

    # --- события
    def mousePressEvent(self, e):                # noqa: N802
        if self._active:
            lv = self.level_at(e.position())
            if self._allowed(lv):
                self.level_requested.emit(lv)
        else:
            self.locked_clicked.emit()

    def mouseMoveEvent(self, e):                 # noqa: N802
        if self._active and e.buttons() & Qt.MouseButton.LeftButton:
            lv = self.level_at(e.position())
            last = self.max_level if self.confirm_last else self.max_level + 1
            if lv != self._level and lv < last and self._allowed(lv):   # на Critical перетаскиванием не попасть
                self.level_requested.emit(lv)

    def wheelEvent(self, e):                     # noqa: N802
        if not self._active:
            self.locked_clicked.emit()
            return
        if True:
            step = 1 if e.angleDelta().y() > 0 else -1
            lv = self._level + step
            while 0 <= lv <= self.max_level and not self._allowed(lv):
                lv += step
            if 0 <= lv <= self.max_level:
                self.level_requested.emit(lv)

    # --- рисование
    def paintEvent(self, e):                     # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        on = self._active
        c = self._center()
        dark = self._dark
        lvl_col = QColor(self.colors[self._level - 1]) if (on and self._level > 0) else None

        # 1. Мягкое анимированное свечение за крутилкой (уровни 1..4)
        if lvl_col is not None:
            pulse = 0.5 + 0.5 * math.sin(self._phase)
            glow_r = 36.0 + self._level * 2.5 + pulse * (3.0 + self._level * 1.2)
            alpha_core = int((70 + self._level * 20) + pulse * (35 + self._level * 10))
            rg = QRadialGradient(c, glow_r)
            c_in = QColor(lvl_col)
            c_in.setAlpha(min(210, alpha_core))
            c_mid = QColor(lvl_col)
            c_mid.setAlpha(int(alpha_core * 0.35))
            c_out = QColor(lvl_col)
            c_out.setAlpha(0)
            rg.setColorAt(0.0, c_in)
            rg.setColorAt(0.58, c_mid)
            rg.setColorAt(1.0, c_out)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(rg))
            p.drawEllipse(c, glow_r, glow_r)

        # 2. Внешняя шкала с мелкими рисками (tick marks) и дугой прогресса
        track_r = 33.0
        tick_outer = 34.5
        tick_inner = 31.5
        for step in range(19):
            ang = self.angles[0] + (self.angles[-1] - self.angles[0]) * (step / 18.0)
            is_active_tick = on and self._level > 0 and ang <= self.angles[self._level] + 0.5
            tc = QColor(lvl_col) if is_active_tick else QColor(255, 255, 255, 45) if dark else QColor(15, 23, 42, 45)
            if not on:
                tc.setAlpha(22)
            elif is_active_tick:
                tc.setAlpha(185)
            p.setPen(QPen(tc, 1.3 if step % 3 == 0 else 0.9, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(self._pt(c, tick_inner, ang), self._pt(c, tick_outer, ang))

        # Анимированный бегущий световой блик по дуге вокруг ручки
        if lvl_col is not None:
            cg = QConicalGradient(c, math.degrees(self._phase))
            c_arc = QColor(lvl_col)
            c_arc.setAlpha(190 if self._level >= 3 else 135)
            c_fade = QColor(lvl_col)
            c_fade.setAlpha(0)
            cg.setColorAt(0.0, c_arc)
            cg.setColorAt(0.32, c_fade)
            cg.setColorAt(0.5, c_arc if self._level >= 3 else c_fade)
            cg.setColorAt(0.82, c_fade)
            cg.setColorAt(1.0, c_arc)
            p.setPen(QPen(QBrush(cg), 1.8 + 0.35 * self._level))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(c, 29.0, 29.0)

        # 3. LED-точки уровней сверху
        fg = QColor(241, 245, 249) if dark else QColor(15, 23, 42)
        for i in range(1, self.max_level + 1):
            pt = self._pt(c, 39.0, self.angles[i])
            lit = on and self._level >= i
            col = QColor(self.colors[i - 1]) if lit else QColor(fg)
            if not lit:
                col.setAlpha((55 if on else 24) if self._allowed(i) else 14)
            if lit:
                halo = QRadialGradient(pt, 7.5)
                hc = QColor(col)
                hc.setAlpha(130)
                hc0 = QColor(col)
                hc0.setAlpha(0)
                halo.setColorAt(0.0, hc)
                halo.setColorAt(1.0, hc0)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QBrush(halo))
                p.drawEllipse(pt, 7.5, 7.5)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(col)
            p.drawEllipse(pt, 3.6, 3.6)
            if lit:
                spec = QColor(255, 255, 255, 190)
                p.setBrush(spec)
                p.drawEllipse(QPointF(pt.x() - 0.9, pt.y() - 0.9), 1.2, 1.2)

        # 4. Подпись OFF
        f = QFont(self.font())
        f.setPixelSize(9)
        f.setBold(True)
        p.setFont(f)
        tc = QColor(fg)
        tc.setAlpha((220 if self._level == 0 else 110) if on else 45)
        p.setPen(tc)
        p.drawText(QRectF(0, self.height() - 17, 36, 14), Qt.AlignmentFlag.AlignCenter, self.zero_text)
        if self.title:                           # подпись крутилки снизу справа: GPU / FAN
            tc2 = QColor(fg)
            tc2.setAlpha(150 if on else 45)
            p.setPen(tc2)
            p.drawText(QRectF(self.width() - 40, self.height() - 17, 40, 14), Qt.AlignmentFlag.AlignCenter, self.title)

        # 5. Падающая тень под металлической ручкой
        r = 24.5
        shadow = QRadialGradient(QPointF(c.x(), c.y() + 3.5), r + 5.0)
        shadow.setColorAt(0.0, QColor(0, 0, 0, 125 if dark else 65))
        shadow.setColorAt(0.75, QColor(0, 0, 0, 55 if dark else 25))
        shadow.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(shadow))
        p.drawEllipse(QPointF(c.x(), c.y() + 3.5), r + 5.0, r + 5.0)

        # 6. Внешняя CNC-металлическая ручка (сгенерированный спрайт с вращением) или фоллбэк
        if self._cap_pm is not None:
            p.save()
            p.translate(c)
            p.rotate(self.angles[self._level])
            if not on:
                p.setOpacity(0.45)
            d = r * 2.0
            p.drawPixmap(QRectF(-r, -r, d, d), self._cap_pm, QRectF(self._cap_pm.rect()))
            p.restore()
            # Светящаяся LED-метка поверх риски на активном уровне
            if lvl_col is not None:
                a = self.angles[self._level]
                p1, p2 = self._pt(c, r - 8.5, a), self._pt(c, r - 2.2, a)
                glow_pen = QColor(lvl_col)
                glow_pen.setAlpha(130)
                p.setPen(QPen(glow_pen, 5.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawLine(p1, p2)
                p.setPen(QPen(lvl_col, 2.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawLine(p1, p2)
                p.setPen(QPen(QColor(255, 255, 255, 220), 1.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawLine(p1, p2)
        else:
            bevel = QLinearGradient(c.x(), c.y() - r, c.x(), c.y() + r)
            if dark:
                bevel.setColorAt(0.0, QColor(90, 102, 128, 230 if on else 120))
                bevel.setColorAt(0.5, QColor(36, 44, 62, 240 if on else 130))
                bevel.setColorAt(1.0, QColor(12, 16, 26, 250 if on else 140))
            else:
                bevel.setColorAt(0.0, QColor(255, 255, 255, 245))
                bevel.setColorAt(0.5, QColor(203, 213, 225, 240))
                bevel.setColorAt(1.0, QColor(148, 163, 184, 240))
            p.setBrush(QBrush(bevel))
            p.setPen(QPen(QColor(0, 0, 0, 110 if dark else 55), 1.0))
            p.drawEllipse(c, r, r)

            ir = r - 3.2
            cap = QLinearGradient(c.x(), c.y() - ir, c.x(), c.y() + ir)
            if dark:
                cap.setColorAt(0.0, QColor(26, 33, 48, 255))
                cap.setColorAt(1.0, QColor(42, 52, 74, 255))
            else:
                cap.setColorAt(0.0, QColor(226, 232, 240, 255))
                cap.setColorAt(1.0, QColor(248, 250, 252, 255))
            p.setBrush(QBrush(cap))
            p.setPen(QPen(QColor(255, 255, 255, 28 if dark else 170), 0.9))
            p.drawEllipse(c, ir, ir)

            a = self.angles[self._level]
            p1, p2 = self._pt(c, 8.5, a), self._pt(c, ir - 3.0, a)
            mark = QColor(lvl_col) if lvl_col is not None else QColor(fg)
            if lvl_col is not None:
                glow_pen = QColor(mark)
                glow_pen.setAlpha(95)
                p.setPen(QPen(glow_pen, 6.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawLine(p1, p2)
            else:
                mark.setAlpha(180 if on else 65)
            p.setPen(QPen(mark, 2.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(p1, p2)
            if lvl_col is not None:
                p.setPen(QPen(QColor(255, 255, 255, 210), 1.1, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawLine(p1, p2)
        p.end()

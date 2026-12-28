"""Крупное уведомление о разгоне: сверху по центру экрана, цвет как у отметки на крутилке.

Показывается 3 секунды и быстро гаснет. Окно поверх всех, клики и фокус не перехватывает.
"""
from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QFont, QFontMetrics, QGuiApplication, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from .knob import COLORS

SHOW_MS = 3000
FADE_MS = 220
OFF_COLOR = "#e2e8f0"          # «выкл»: нейтральный светлый
WARN_COLOR = "#94a3b8"         # «недоступно»: серый


def level_color(level: int) -> str:
    """Цвет уровня 1..4 тот же, что у его отметки на крутилке; 0 = нейтральный."""
    return COLORS[level - 1] if 1 <= level <= len(COLORS) else OFF_COLOR


def font_px(screen_h: int) -> int:
    """Крупный шрифт, растёт с разрешением: 1080p -> 43, 1440p -> 58, 4K -> 86."""
    return max(28, min(96, round(screen_h / 25)))


class OcBanner(QWidget):
    def __init__(self):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint |
                         Qt.WindowType.Tool | Qt.WindowType.WindowTransparentForInput |
                         Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._text, self._sub, self._color, self._px = "", "", OFF_COLOR, 43
        self._hold = QTimer(self)
        self._hold.setSingleShot(True)
        self._hold.timeout.connect(self._fade)
        self._anim = QPropertyAnimation(self, b"windowOpacity", self)
        self._anim.setDuration(FADE_MS)
        self._anim.setEasingCurve(QEasingCurve.Type.InQuad)
        self._anim.finished.connect(self._faded)
        from . import topmost
        self._topmost = topmost
        self._top_timer = QTimer(self)              # пока видно — держимся над игрой
        self._top_timer.setInterval(300)
        self._top_timer.timeout.connect(lambda: topmost.raise_top(self))

    def _fonts(self) -> tuple[QFont, QFont]:
        big = QFont(self.font())
        big.setPixelSize(self._px)
        big.setWeight(QFont.Weight.Black)
        small = QFont(self.font())
        small.setPixelSize(max(13, round(self._px * 0.4)))
        small.setWeight(QFont.Weight.DemiBold)
        return big, small

    def show_message(self, text: str, color: str, sub: str = "") -> None:
        """Показать (или заменить уже показанное) сообщение и заново отсчитать 3 секунды."""
        self._anim.stop()
        self._text, self._sub, self._color = text, sub, color
        scr = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        g = scr.geometry() if scr is not None else None
        self._px = font_px(g.height() if g is not None else 1080)
        big, small = self._fonts()
        fm, fs = QFontMetrics(big), QFontMetrics(small)
        pad_x, pad_y = round(self._px * 0.7), round(self._px * 0.32)
        w = max(fm.horizontalAdvance(text), fs.horizontalAdvance(sub) if sub else 0) + 2 * pad_x
        h = fm.height() + (fs.height() if sub else 0) + 2 * pad_y
        if g is not None:
            w = min(w, g.width() - 40)
            self.setGeometry(g.x() + (g.width() - w) // 2, g.y() + max(12, round(g.height() * 0.045)), w, h)
        else:
            self.resize(w, h)
        self.setWindowOpacity(1.0)
        self.show()
        self.raise_()
        self.update()
        self._hold.start(SHOW_MS)
        self._topmost.prepare(self)
        self._top_timer.start()

    def _fade(self) -> None:
        self._anim.setStartValue(1.0)
        self._anim.setEndValue(0.0)
        self._anim.start()

    def _faded(self) -> None:
        if self.windowOpacity() <= 0.01:
            self.hide()
            self._top_timer.stop()

    def paintEvent(self, ev):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        col = QColor(self._color)
        p.setPen(QPen(col, 2))
        p.setBrush(QColor(8, 10, 16, 215))            # тёмная подложка: читается поверх любой игры
        p.drawRoundedRect(r, r.height() * 0.28, r.height() * 0.28)
        big, small = self._fonts()
        fm, fs = QFontMetrics(big), QFontMetrics(small)
        total = fm.height() + (fs.height() if self._sub else 0)
        top = (self.height() - total) / 2
        path = QPainterPath()                          # текст с тёмной обводкой
        x = (self.width() - fm.horizontalAdvance(self._text)) / 2
        path.addText(x, top + fm.ascent(), big, self._text)
        p.setPen(QPen(QColor(0, 0, 0, 200), max(2.0, self._px / 14), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                      Qt.PenJoinStyle.RoundJoin))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(col)
        p.drawPath(path)
        if self._sub:
            p.setFont(small)
            p.setPen(QColor(226, 232, 240))
            p.drawText(QRectF(0, top + fm.height(), self.width(), fs.height()), Qt.AlignmentFlag.AlignCenter, self._sub)
        p.end()


class LowBatteryBanner(QWidget):
    """Огромное мигающее предупреждение по центру экрана: батарея садится. Клики и фокус не перехватывает."""
    SHOW_MS = 10000
    BLINK_MS = 600                 # меньше двух вспышек в секунду: чаще опасно для людей с эпилепсией
    COLOR = "#f43f5e"

    def __init__(self):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint |
                         Qt.WindowType.Tool | Qt.WindowType.WindowTransparentForInput |
                         Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._title, self._percent, self._sub, self._bright = "", "", "", True
        from . import topmost
        self._topmost = topmost
        self._blink = QTimer(self)
        self._blink.setInterval(self.BLINK_MS)
        self._blink.timeout.connect(self._tick)
        self._hold = QTimer(self)
        self._hold.setSingleShot(True)
        self._hold.timeout.connect(self.stop)

    def show_warning(self, title: str, percent: int, sub: str) -> None:
        self._title, self._percent, self._sub, self._bright = title, f"{percent}%", sub, True
        scr = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        if scr is not None:
            g = scr.geometry()
            w, h = round(g.width() * 0.7), round(g.height() * 0.6)
            self.setGeometry(g.x() + (g.width() - w) // 2, g.y() + (g.height() - h) // 2, w, h)
        else:
            self.resize(1200, 600)
        self.show()
        self.raise_()
        self._topmost.prepare(self)
        self._blink.start()
        self._hold.start(self.SHOW_MS)

    def stop(self) -> None:
        self._blink.stop()
        self._hold.stop()
        self.hide()

    def _tick(self) -> None:
        self._bright = not self._bright
        self._topmost.raise_top(self)
        self.update()

    def _font(self, share: float, weight, text: str) -> QFont:
        """Шрифт высотой в долю окна, но не шире окна."""
        f = QFont(self.font())
        f.setWeight(weight)
        px = max(12, round(self.height() * share))
        f.setPixelSize(px)
        room, width = self.width() * 0.9, QFontMetrics(f).horizontalAdvance(text)
        if width > room:
            f.setPixelSize(max(12, int(px * room / width)))
        return f

    def paintEvent(self, ev):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(4, 4, -4, -4)
        col = QColor(self.COLOR)
        p.setPen(QPen(col, 6))
        p.setBrush(col if self._bright else QColor(8, 10, 16, 235))
        p.drawRoundedRect(r, 40, 40)
        ink = QColor("#ffffff") if self._bright else col
        h = self.height()
        for text, top, share, weight, c in (
                (self._title, 0.08, 0.13, QFont.Weight.Black, ink),
                (self._percent, 0.24, 0.42, QFont.Weight.Black, ink),
                (self._sub, 0.76, 0.075, QFont.Weight.DemiBold, QColor("#ffffff"))):
            p.setFont(self._font(share, weight, text))
            p.setPen(c)
            p.drawText(QRectF(0, h * top, self.width(), h * share * 1.25), Qt.AlignmentFlag.AlignCenter, text)
        p.end()

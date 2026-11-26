"""Оверлей поверх игры: FPS, частота ядра и памяти, температуры. Окно прозрачное для мыши, ничего не внедряет в игру.
Видно над играми в оконном и безрамочном режиме (в «настоящем» полноэкранном Windows может его скрыть)."""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from ..i18n import tr


def format_lines(snap_oc: dict, data: dict, fps: float | None, fps_available: bool,
                 energy=None, tariff: float = 0.0, currency: str = "") -> list[str]:
    """Строки оверлея. data — выборка Sensors.sample()."""
    g = (data or {}).get("gpu") or {}
    out = []
    if fps is not None:                     # показываем только то, что реально измеряется, без «нужен…»
        out.append(f"FPS  {fps:.0f}")
    elif fps_available:
        out.append("FPS  —")
    core = g.get("clock")
    if core:
        out.append(tr("Ядро GPU") + f"  {core:.0f} МГц")
    mem = g.get("mem_clock")
    if mem:
        out.append(tr("Память GPU") + f"  {mem:.0f} МГц")
    t = g.get("temp")
    if t is not None:
        out.append(tr("GPU t°") + f"  {t:.0f}°C")
    ct = (data or {}).get("cpu_temp")
    if ct is not None:
        out.append(tr("CPU t°") + f"  {ct:.0f}°C")
    if snap_oc.get("applied"):
        out.append(tr("Разгон") + f"  +{snap_oc['offset']} МГц")
    elif snap_oc.get("available"):
        out.append(tr("Разгон") + "  " + tr("выкл"))
    if energy is not None:
        from ..energy import fmt_money
        w = energy.watts
        out.append(tr("Мощность") + "  " + (("" if energy.source == "battery" else "≈") + f"{w:.0f} Вт" if w is not None else "—"))
        kwh = energy.total_wh / 1000.0
        line = tr("Энергия") + f"  {kwh:.2f} " + tr("кВт·ч")
        if tariff > 0:
            line += "  " + fmt_money(energy.cost(), currency)
        out.append(line)
    return out


SEP = "   |   "


def bar_metrics(screen_w: int, screen_h: int) -> tuple[int, int]:
    """Размер шрифта и высота полосы от разрешения (логические пиксели): 1080p ~13 px, 1440p ~18, 4K без масштаба ~27."""
    font_px = max(11, min(32, round(screen_h / 80)))
    return font_px, round(font_px * 2.0)


class OverlayWindow(QWidget):
    """Полоса во всю ширину экрана сверху, данные в одну строку через разделитель."""

    def __init__(self):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint |
                         Qt.WindowType.Tool | Qt.WindowType.WindowTransparentForInput |
                         Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 0, 16, 0)
        self.label = QLabel()
        self.label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.label.setStyleSheet("color:#e8ffe8;background:transparent;")
        lay.addWidget(self.label)
        self._geom = None
        from . import topmost
        self._topmost = topmost
        self._top_timer = QTimer(self)              # игры сами встают «поверх всех»: раз в секунду поднимаемся выше
        self._top_timer.setInterval(1000)
        self._top_timer.timeout.connect(lambda: topmost.raise_top(self))

    def showEvent(self, e):                         # noqa: N802
        super().showEvent(e)
        self._topmost.prepare(self)
        self._top_timer.start()

    def hideEvent(self, e):                         # noqa: N802
        self._top_timer.stop()
        super().hideEvent(e)

    def _fit_screen(self):
        from PySide6.QtGui import QGuiApplication
        scr = QGuiApplication.primaryScreen()
        if scr is None:
            return
        g = scr.geometry()
        key = (g.x(), g.y(), g.width(), g.height())
        if key == self._geom:
            return
        self._geom = key
        font_px, h = bar_metrics(g.width(), g.height())
        f = QFont("Consolas")
        f.setPixelSize(font_px)
        f.setBold(True)
        self.label.setFont(f)
        self.setGeometry(g.x(), g.y(), g.width(), h)

    def paintEvent(self, e):                     # noqa: N802
        from PySide6.QtGui import QColor, QPainter
        p = QPainter(self)
        p.setBrush(QColor(10, 12, 16, 150))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRect(self.rect())

    def set_lines(self, lines: list[str]):
        self._fit_screen()                       # разрешение могли сменить на лету
        self.label.setText(SEP.join(" ".join(x.split()) for x in lines))

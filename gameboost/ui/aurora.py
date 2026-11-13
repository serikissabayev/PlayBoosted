"""Встроенный «полупрозрачный» фон: мягкий цветной градиент, который рисует сама программа.
Работает везде (Windows 10/11, Linux), не зависит от DWM и настроек прозрачности системы."""
from __future__ import annotations

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QBrush, QColor, QPainter, QPixmap, QRadialGradient
from PySide6.QtWidgets import QWidget

SCHEMES = {
    "dark": dict(base=(11, 14, 20), blobs=[((0.12, 0.14), 0.70, (16, 85, 68)),
                                           ((0.88, 0.12), 0.60, (14, 68, 96)),
                                           ((0.55, 0.92), 0.75, (30, 41, 82))]),
    "light": dict(base=(240, 244, 250), blobs=[((0.12, 0.14), 0.70, (186, 236, 218)),
                                               ((0.88, 0.12), 0.60, (186, 224, 245)),
                                               ((0.55, 0.92), 0.75, (214, 222, 248))]),
}


def title_color(theme: str) -> tuple[int, int, int]:
    """Цвет, под который красим заголовок окна (верх градиента)."""
    return SCHEMES.get(theme, SCHEMES["dark"])["base"]


def render(w: int, h: int, theme: str) -> QPixmap:
    sc = SCHEMES.get(theme, SCHEMES["dark"])
    pm = QPixmap(max(1, w), max(1, h))
    pm.fill(QColor(*sc["base"]))
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    for (fx, fy), radius, rgb in sc["blobs"]:
        r = max(w, h) * radius
        g = QRadialGradient(QPointF(w * fx, h * fy), r)
        g.setColorAt(0.0, QColor(*rgb, 255))
        g.setColorAt(0.55, QColor(*rgb, 90))
        g.setColorAt(1.0, QColor(*rgb, 0))
        p.setBrush(QBrush(g))
        p.drawRect(0, 0, w, h)
    p.end()
    return pm


class AuroraRoot(QWidget):
    """Корневой виджет окна. В режиме aurora рисует градиент, иначе остаётся прозрачным (под ним Mica/Acrylic или сплошной фон)."""

    def __init__(self):
        super().__init__()
        self._on = False
        self._theme = "dark"
        self._cache: tuple | None = None

    def set_style(self, on: bool, theme: str):
        self._on, self._theme, self._cache = on, theme, None
        self.update()

    def paintEvent(self, e):  # noqa: N802
        if not self._on:
            return
        key = (self.width(), self.height(), self._theme)
        if self._cache is None or self._cache[0] != key:
            self._cache = (key, render(self.width(), self.height(), self._theme))
        p = QPainter(self)
        p.drawPixmap(0, 0, self._cache[1])

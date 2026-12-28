"""Иконки рисуются кодом, без внешних файлов."""
from __future__ import annotations

import hashlib

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (QBrush, QColor, QFont, QIcon, QLinearGradient, QPainter, QPainterPath,
                         QPen, QPixmap, QPolygonF)

GREEN = QColor("#4caf2a")
TEAL = QColor("#2a9d8f")
AMBER = QColor("#e0a020")
RED = QColor("#d64545")


def _bolt(p: QPainter, rect: QRectF, color=Qt.GlobalColor.white):
    x, y, w, h = rect.x(), rect.y(), rect.width(), rect.height()
    poly = QPolygonF([QPointF(x + w * .58, y), QPointF(x + w * .15, y + h * .56), QPointF(x + w * .46, y + h * .56),
                      QPointF(x + w * .38, y + h), QPointF(x + w * .85, y + h * .40), QPointF(x + w * .54, y + h * .40)])
    p.setBrush(QBrush(QColor(color)))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawPolygon(poly)


def _mark(p: QPainter, rect: QRectF, color=Qt.GlobalColor.white, ring=True):
    """Знак PlayBoosted: треугольник Play внутри незамкнутого кольца-«спидометра» (разрыв снизу справа)."""
    x, y, w, h = rect.x(), rect.y(), rect.width(), rect.height()
    d = min(w, h)
    cx, cy = x + w / 2, y + h / 2
    if ring:
        pen = QPen(QColor(color), d * .10, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        r = d * .46
        p.drawArc(QRectF(cx - r, cy - r, 2 * r, 2 * r), 60 * 16, 270 * 16)   # от 60° против часовой на 270°
    tri = QPainterPath()
    pts = [QPointF(cx - d * .13, cy - d * .24), QPointF(cx + d * .27, cy), QPointF(cx - d * .13, cy + d * .24)]
    tri.moveTo((pts[0] + pts[1]) / 2)
    for i in range(3):
        a_, b_, c_ = pts[i], pts[(i + 1) % 3], pts[(i + 2) % 3]
        tri.quadTo(b_, (b_ + c_) / 2)
    tri.closeSubpath()
    p.setBrush(QBrush(QColor(color)))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawPath(tri)


def _pad_path(rect: QRectF) -> QPainterPath:
    """Силуэт геймпада: широкий корпус, две ручки, выемка снизу посередине. Общая форма, без чужих символов."""
    x, y, w, h = rect.x(), rect.y(), rect.width(), rect.height()

    def P(u, v):
        return QPointF(x + w * u, y + h * v)
    path = QPainterPath()
    path.moveTo(P(.30, .22))
    path.lineTo(P(.70, .22))
    path.cubicTo(P(.80, .22), P(.86, .26), P(.90, .36))          # правое плечо
    path.cubicTo(P(.95, .52), P(1.00, .72), P(.99, .82))          # внешний край правой ручки
    path.cubicTo(P(.97, .94), P(.84, .96), P(.77, .84))           # низ ручки
    path.cubicTo(P(.72, .75), P(.68, .68), P(.58, .68))           # внутрь к выемке
    path.lineTo(P(.42, .68))
    path.cubicTo(P(.32, .68), P(.28, .75), P(.23, .84))
    path.cubicTo(P(.16, .96), P(.03, .94), P(.01, .82))
    path.cubicTo(P(.00, .72), P(.05, .52), P(.10, .36))
    path.cubicTo(P(.14, .26), P(.20, .22), P(.30, .22))
    path.closeSubpath()
    return path


def _pad(p: QPainter, rect: QRectF, body=Qt.GlobalColor.white, cut=Qt.GlobalColor.black, fill=None):
    """Геймпад: крестовина слева, две круглые кнопки справа по диагонали. cut: цвет «вырезов» (обычно цвет фона)."""
    x, y, w, h = rect.x(), rect.y(), rect.width(), rect.height()
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(fill if fill is not None else QBrush(QColor(body)))
    p.drawPath(_pad_path(rect))
    p.setBrush(QBrush(QColor(cut)))
    t, l = w * .075, w * .21                      # толщина и длина крестовины
    cx, cy = x + w * .28, y + h * .45
    p.drawRoundedRect(QRectF(cx - l / 2, cy - t / 2, l, t), t * .35, t * .35)
    p.drawRoundedRect(QRectF(cx - t / 2, cy - l / 2, t, l), t * .35, t * .35)
    r = w * .052
    for u, v in ((.72, .36), (.82, .50)):
        p.drawEllipse(QPointF(x + w * u, y + h * v), r, r)


def _leaf(p: QPainter, rect: QRectF):
    path = QPainterPath()
    x, y, w, h = rect.x(), rect.y(), rect.width(), rect.height()
    path.moveTo(x + w * .15, y + h * .85)
    path.cubicTo(x + w * .05, y + h * .25, x + w * .45, y + h * .02, x + w * .92, y + h * .08)
    path.cubicTo(x + w * .98, y + h * .55, x + w * .65, y + h * .95, x + w * .15, y + h * .85)
    p.setBrush(QBrush(QColor("white")))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawPath(path)
    p.setPen(QPen(QColor(TEAL), max(1.5, w * .06)))
    p.drawLine(QPointF(x + w * .2, y + h * .8), QPointF(x + w * .65, y + h * .35))


def mode_pixmap(mode: str, size: int = 64, ok: bool = True) -> QPixmap:
    from pathlib import Path
    asset_name = {"max": "mode_game.png", "balanced": "mode_light.png"}.get(mode, "mode_quiet.png")
    asset = Path(__file__).with_name("assets") / asset_name
    if asset.exists():
        base = QPixmap(str(asset))
        if not base.isNull():
            pm = base.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio,
                             Qt.TransformationMode.SmoothTransformation)
            if not ok:
                p = QPainter(pm)
                p.setRenderHint(QPainter.RenderHint.Antialiasing)
                r = max(8.0, size * 0.28)
                cx, cy = size - r * 0.65, size - r * 0.65
                p.setBrush(QBrush(QColor(RED)))
                p.setPen(QPen(QColor("#0b0e14"), max(1.0, size * 0.03)))
                p.drawEllipse(QPointF(cx, cy), r * 0.55, r * 0.55)
                p.setPen(QPen(QColor("white"), max(1.5, size * 0.05), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawLine(QPointF(cx, cy - r * 0.22), QPointF(cx, cy + r * 0.05))
                p.drawPoint(QPointF(cx, cy + r * 0.24))
                p.end()
            return pm
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    col = GREEN if mode == "max" else AMBER if mode == "balanced" else TEAL
    if not ok:
        col = RED
    p.setBrush(QBrush(col))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawEllipse(QRectF(size * .04, size * .04, size * .92, size * .92))
    inner = QRectF(size * .27, size * .22, size * .46, size * .56)
    if mode == "max":
        _pad(p, QRectF(size * .16, size * .20, size * .68, size * .60), cut=col)
    else:
        _leaf(p, QRectF(size * .25, size * .25, size * .5, size * .5))
    if not ok:  # маленький восклицательный знак
        p.setPen(QPen(QColor("white"), size * .08, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(size * .5, size * .28), QPointF(size * .5, size * .55))
        p.drawPoint(QPointF(size * .5, size * .72))
    p.end()
    return pm


def mode_icon(mode: str, ok: bool = True) -> QIcon:
    ic = QIcon()
    for s in (16, 24, 32, 48, 64):
        ic.addPixmap(mode_pixmap(mode, s, ok))
    return ic


def app_icon(size: int = 256) -> QIcon:
    from pathlib import Path
    png = Path(__file__).with_name("app_icon.png")
    if not png.exists():
        png = Path(__file__).resolve().parents[2] / "icon.ico"
    if png.exists():
        base = QPixmap(str(png))
        if not base.isNull():
            ic = QIcon()
            for s in (16, 24, 32, 44, 48, 64, 128, size):
                ic.addPixmap(base.scaled(s, s, Qt.AspectRatioMode.KeepAspectRatio,
                                         Qt.TransformationMode.SmoothTransformation))
            return ic
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    ic = QIcon()
    ic.addPixmap(pm)
    return ic


def tile_pixmap(name: str, w: int, h: int) -> QPixmap:
    """Плитка-обложка для карточки игры: градиент от хэша имени и первая буква."""
    hv = int(hashlib.md5(name.encode("utf-8", "ignore")).hexdigest()[:6], 16)
    hue = hv % 360
    c1 = QColor.fromHsl(hue, 150, 95)
    c2 = QColor.fromHsl((hue + 40) % 360, 170, 55)
    pm = QPixmap(w, h)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    path = QPainterPath()
    path.addRoundedRect(QRectF(0, 0, w, h), 14, 14)
    p.setClipPath(path)
    g = QLinearGradient(0, 0, w, h)
    g.setColorAt(0, c1)
    g.setColorAt(1, c2)
    p.fillRect(0, 0, w, h, QBrush(g))
    p.setPen(QColor(255, 255, 255, 40))
    f = QFont("Segoe UI", int(h * .7))
    f.setBold(True)
    p.setFont(f)
    p.drawText(QRectF(w * .3, -h * .1, w * .7, h * 1.1), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
               (name.strip()[:1] or "?").upper())
    p.setPen(QColor("white"))
    f2 = QFont("Segoe UI", 15)
    f2.setBold(True)
    p.setFont(f2)
    p.drawText(QRectF(12, 0, w - 24, h - 12), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom
               | Qt.TextFlag.TextWordWrap, name[:34])
    p.end()
    return pm


def write_check_png(path: str) -> str:
    """Белая галочка для QCheckBox::indicator:checked (в QSS можно только через файл)."""
    import os
    if not os.path.exists(path):
        pm = QPixmap(36, 36)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(QColor("white"), 4.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawPolyline(QPolygonF([QPointF(9, 19), QPointF(15.5, 25.5), QPointF(27, 11)]))
        p.end()
        pm.save(path, "PNG")
    return path


def write_arrow_pngs(folder: str, theme: str) -> tuple[str, str]:
    """Стрелки вверх и вниз для полей с числом (в QSS можно только через файл)."""
    import os
    color = "#475569" if theme == "light" else "#cbd5e1"
    out = []
    for name, ys in (("up", (23, 13, 23)), ("down", (13, 23, 13))):
        path = os.path.join(folder, f"arrow_{name}_{theme}.png")
        if not os.path.exists(path):
            pm = QPixmap(36, 36)
            pm.fill(Qt.GlobalColor.transparent)
            p = QPainter(pm)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setPen(QPen(QColor(color), 5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.drawPolyline(QPolygonF([QPointF(x, y) for x, y in zip((8, 18, 28), ys)]))
            p.end()
            pm.save(path, "PNG")
        out.append(path)
    return out[0], out[1]


def load_fonts() -> str:
    """Подключает вшитый шрифт Inter (папка gameboost/ui/fonts). Возвращает имя семейства или ''."""
    from pathlib import Path
    from PySide6.QtGui import QFontDatabase
    fam = ""
    for f in sorted((Path(__file__).parent / "fonts").glob("*.ttf")):
        i = QFontDatabase.addApplicationFont(str(f))
        if i >= 0 and not fam:
            fam = (QFontDatabase.applicationFontFamilies(i) or [""])[0]
    return fam

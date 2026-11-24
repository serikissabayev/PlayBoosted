"""Вкладка «Монитор»: экранчик в стиле терминала с температурой, частотами и потреблением."""
from __future__ import annotations

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QFrame, QLabel, QVBoxLayout, QWidget

from ..i18n import tr
from ..sensors import Sensors
from .pages import _label, _page_layout

SPARK = "▁▂▃▄▅▆▇█"
OK, WARN, HOT, DIM = "#6fdc4a", "#f0b429", "#ff5a5a", "#7f8c8d"


def bar(value, vmax=100.0, width=22) -> str:
    if value is None or not vmax:
        return "░" * width
    n = max(0, min(width, round(width * value / vmax)))
    return "█" * n + "░" * (width - n)


def spark(values, lo=0.0, hi=100.0) -> str:
    vs = [v for v in values if v is not None]
    if not vs:
        return ""
    out = []
    for v in values:
        if v is None:
            out.append(" ")
        else:
            i = int((max(lo, min(hi, v)) - lo) / (hi - lo or 1) * (len(SPARK) - 1))
            out.append(SPARK[i])
    return "".join(out)


def color_for(value, warn, hot) -> str:
    if value is None:
        return DIM
    return HOT if value >= hot else WARN if value >= warn else OK


def fmt(v, unit="", digits=0) -> str:
    return tr("н/д") if v is None else f"{v:.{digits}f}{unit}"


def render(d: dict, hist: dict) -> str:
    """HTML-текст экранчика. Вынесено в функцию, чтобы тестировать без окна."""
    def line(label, value_html, bar_html=""):
        return f"<span style='color:{DIM}'>{label:<14}</span>{value_html} {bar_html}"

    def col(v, text, warn, hot):
        return f"<span style='color:{color_for(v, warn, hot)}'>{text}</span>"

    g = d.get("gpu")
    rows = []
    if g:                                   # видеокарта, которую программа реально нашла; без неё блока нет совсем
        rows.append(f"<b>GPU</b>  {g.get('name') or ''}")
        if g.get("temp") is not None:
            rows.append(line(tr("Темп."), col(g["temp"], f"{fmt(g['temp'], ' °C'):>8}", 70, 83),
                             col(g["temp"], bar(g["temp"], 100), 70, 83)))
        if g.get("util") is not None:
            rows.append(line(tr("Загрузка"), col(g["util"], f"{fmt(g['util'], ' %'):>8}", 80, 98),
                             col(g["util"], bar(g["util"]), 80, 98)))
        if g.get("clock") is not None:
            rows.append(line(tr("Частота"), f"{fmt(g['clock'], ' MHz'):>8}",
                             bar(g["clock"], g.get("clock_max") or g["clock"] or 1)))
        if g.get("power") is not None:
            rows.append(line(tr("Мощность"), f"{fmt(g['power'], ' W', 1):>8}",
                             bar(g["power"], g.get("power_limit") or g["power"] or 1) +
                             (f" / {g['power_limit']:.0f} W" if g.get("power_limit") else "")))
        if g.get("mem_used") is not None and g.get("mem_total"):
            rows.append(line(tr("Память"), f"{fmt(g['mem_used'], ' MB'):>8}", bar(g["mem_used"], g["mem_total"])))
        if any(v is not None for v in hist["gpu_temp"]):
            rows.append(f"<span style='color:{DIM}'>{tr('история темп.'):<14}</span>{spark(list(hist['gpu_temp']), 30, 100)}")
        rows.append("")
    rows.append("<b>CPU</b>")
    u = d.get("cpu_util")
    rows.append(line(tr("Загрузка"), col(u, f"{fmt(u, ' %'):>8}", 80, 97), col(u, bar(u), 80, 97)))
    if d.get("cpu_clock") is not None:
        rows.append(line(tr("Частота"), f"{fmt(d.get('cpu_clock'), ' MHz'):>8}",
                         bar(d.get("cpu_clock"), d.get("cpu_clock_max") or d.get("cpu_clock") or 1)))
    if d.get("cpu_temp") is not None:
        rows.append(line(tr("Темп."), col(d.get("cpu_temp"), f"{fmt(d.get('cpu_temp'), ' °C'):>8}", 75, 90)))
    if d.get("cpu_power") is not None:
        rows.append(line(tr("Мощность"), f"{fmt(d.get('cpu_power'), ' W', 1):>8}"))
    rows.append(f"<span style='color:{DIM}'>{tr('история загр.'):<14}</span>{spark(list(hist['cpu_util']))}")
    bp = d.get("bat_percent")
    if bp is not None:                      # нет батареи (настольный ПК) — раздела нет вовсе
        rows.append("")
        rows.append(f"<b>{tr('БАТАРЕЯ')}</b>")
        state = tr("от сети") if d.get("bat_plugged") else tr("от батареи")
        rows.append(line(tr("Заряд"), f"{fmt(bp, ' %'):>8}", bar(bp) + f"  {state}"))
        w = d.get("bat_watts")
        if w is not None:
            what = tr("заряд") if d.get("bat_charging") else tr("разряд")
            rows.append(line(tr("Ток"), f"{fmt(w, ' W', 1):>8}", f"<span style='color:{DIM}'>{what}</span>"))
    return "<br>".join(rows).replace("  ", "&nbsp;&nbsp;")


class MonitorPage(QWidget):
    def __init__(self, ctl):
        super().__init__()
        self.ctl = ctl
        self.sensors = Sensors()
        lay = _page_layout(self)
        lay.addWidget(_label(tr("Монитор"), "h1"))
        lay.addWidget(_label(tr("Живые показания железа. Обновляются раз в секунду, пока открыта эта вкладка."), "sub", True))
        screen = QFrame()
        screen.setObjectName("termScreen")
        screen.setToolTip(tr("Температура, частоты и потребление видеокарты, процессора и батареи"))
        sl = QVBoxLayout(screen)
        sl.setContentsMargins(20, 16, 20, 16)
        self.text = QLabel()
        self.text.setObjectName("termText")
        self.text.setTextFormat(__import__("PySide6.QtCore", fromlist=["Qt"]).Qt.TextFormat.RichText)
        sl.addWidget(self.text)
        sl.addStretch(1)
        lay.addWidget(screen, 1)
        self.destroyed.connect(self.sensors.stop)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.text.setText(tr("Собираю данные…"))

    def showEvent(self, e):
        super().showEvent(e)
        self.sensors.start()
        self.timer.start(1000)

    def hideEvent(self, e):
        super().hideEvent(e)
        self.sensors.stop()
        self.timer.stop()

    def refresh(self):
        if self.sensors.data:
            self.text.setText(render(self.sensors.data, self.sensors.hist))

"""Счётчик энергии и денег за электричество.

Мощность берём так:
* ноутбук от батареи: скорость разряда батареи (это вся система, самый точный вариант);
* от сети: видеокарта (её мощность от драйвера: NVIDIA, Radeon) + процессор (LibreHardwareMonitor, если есть,
  иначе оценка по загрузке) + условная база платформы (экран, память, SSD). Это ОЦЕНКА.
Накопленное хранится в настройках и переживает перезапуск; сбрасывается кнопкой в Настройках.
"""
from __future__ import annotations

import time
from datetime import date

BASE_WATTS = 12.0               # экран, память, накопители, чипсет ноутбука (усреднённо)
CPU_IDLE_W, CPU_FULL_W = 5.0, 45.0
MAX_GAP_SEC = 15.0              # дольше датчики молчали (сон, зависание) — этот промежуток не считаем


def estimate_watts(d: dict) -> tuple[float | None, str]:
    """(ватты, источник): 'battery' точное значение, 'estimate' оценка от сети, None если данных нет."""
    if not d:
        return None, ""
    if d.get("bat_watts") and d.get("bat_charging") is False and d.get("bat_plugged") is False:
        return float(d["bat_watts"]), "battery"
    g = (d.get("gpu") or {}).get("power") or 0.0
    cpu = d.get("cpu_power")
    if cpu is None:
        util = d.get("cpu_util")
        if util is None:
            return None, ""
        cpu = CPU_IDLE_W + (CPU_FULL_W - CPU_IDLE_W) * float(util) / 100.0
    return BASE_WATTS + float(g) + float(cpu), "estimate"


def money(wh: float, tariff: float) -> float:
    return wh / 1000.0 * tariff


def fmt_money(v: float, currency: str) -> str:
    s = f"{v:,.2f}".replace(",", " ") if v < 1000 else f"{v:,.0f}".replace(",", " ")
    return f"{s} {currency}".strip()


class EnergyMeter:
    def __init__(self, store, clock=time.monotonic):
        self.store = store
        self.clock = clock
        self.watts: float | None = None
        self.source = ""
        self.session_wh = 0.0
        self._last_ts: float | None = None
        self._dirty_since: float | None = None
        s = store.settings
        if not s.energy_since:
            s.energy_since = date.today().isoformat()

    @property
    def total_wh(self) -> float:
        return float(self.store.settings.energy_wh)

    def add_sample(self, d: dict) -> None:
        now = self.clock()
        w, src = estimate_watts(d)
        self.watts, self.source = w, src
        if w is not None and self._last_ts is not None:
            dt = now - self._last_ts
            if 0 < dt <= MAX_GAP_SEC:
                wh = w * dt / 3600.0
                self.store.settings.energy_wh = self.total_wh + wh
                self.session_wh += wh
                if self._dirty_since is None:
                    self._dirty_since = now
        self._last_ts = now
        if self._dirty_since is not None and now - self._dirty_since >= 60:      # пишем на диск раз в минуту
            self.flush()

    def flush(self) -> None:
        if self._dirty_since is not None:
            self.store.save()
            self._dirty_since = None

    def reset(self) -> None:
        s = self.store.settings
        s.energy_wh = 0.0
        s.energy_since = date.today().isoformat()
        self.session_wh = 0.0
        self._dirty_since = None
        self.store.save()

    def cost(self, wh: float | None = None) -> float:
        return money(self.total_wh if wh is None else wh, float(self.store.settings.tariff))

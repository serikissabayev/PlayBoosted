"""Ядро: следит за процессами, запоминает игры и переключает питание.

Режим питания выбирает только человек (здесь или в самой системе), запуск игры его не меняет.
Игра считается запущенной, пока ЖИВ её запомненный процесс, а не пока есть нагрузка: от этого
зависят разгон по памяти игры, кулер, пауза фильтра мыши и защита батареи.
"""
from __future__ import annotations

import logging
import os
import sys
import threading
import time
from collections import deque
from dataclasses import asdict, dataclass, fields
from pathlib import Path

from .config import (MODE_BALANCED, MODE_MAX, MODE_SAVER, MODES, Store, atomic_write_json, data_dir, read_json,
                     win_basename)
from .gpu import GpuMonitor
from . import fan as fanmod
from .session import SessionWatch
from . import smart as smartmod
from . import gpuoc
from .i18n import tr, retr
from .power import session_ending
from .power import (OVERLAY_BALANCED, OVERLAY_EFFICIENCY, OVERLAY_PERFORMANCE, PowerBackend,
                    Profile)
from .procs import ProcInfo, list_processes

log = logging.getLogger("gameboost.engine")
SYSTEM_DIRS_LINUX = ("/usr/bin/", "/usr/sbin/", "/bin/", "/sbin/", "/usr/libexec/", "/snap/", "/usr/lib/systemd/")

GRACE_SEC = 4.0          # короткие провалы нагрузки не сбрасывают таймер "горячего" процесса
RETRY_APPLY_SEC = 10.0   # пауза между повторами, если питание не удалось переключить
OC_DROP_SEC = 600.0      # разгон слетел второй раз за это время: перестаём его возвращать
OC_COOL_C = 75           # после перегрева разгон возвращается, только когда видеокарта остыла до этой
BLIND_SEC = 30.0         # столько ждём пропавшую температуру, потом снимаем разгон и тихий кулер
AFTER_GAME_SEC = 6.0     # игра закрыта: ждём столько, вдруг её перезапускает лаунчер, потом всё сбрасываем
SETTLE_SEC = 15.0        # после смены сети/батареи система сама переставляет режим: это не выбор человека

MODE_OVERLAY = {MODE_SAVER: OVERLAY_EFFICIENCY, MODE_BALANCED: OVERLAY_BALANCED, MODE_MAX: OVERLAY_PERFORMANCE}
OVERLAY_MODE = {v: k for k, v in MODE_OVERLAY.items()}


def default_profile(s) -> Profile:
    """Питание, каким оно было до запуска программы (не запомнено: сбалансированный и 100%)."""
    if not s.orig_saved:
        return Profile("default", OVERLAY_BALANCED, 100, 100)
    return Profile("default", s.orig_overlay if s.orig_overlay in OVERLAY_MODE else OVERLAY_BALANCED,
                   s.orig_cpu_ac, s.orig_cpu_dc)


@dataclass
class Tracked:
    pid: int
    ctime: float
    name: str
    exe: str
    reason: str      # known | gpu
    label: str       # человекочитаемое имя игры
    since: float     # wall-clock
    game_id: str = ""       # игра из списка (для умного режима)


class Engine:
    def __init__(self, store: Store, power: PowerBackend, gpu: GpuMonitor, lister=None,
                 clock=None, state_file: Path | None = None, oc=None, fan=None, temps=None, session=None):
        self.store = store
        self.power = power
        self.gpu = gpu
        self.lister = lister or list_processes
        self.clock = clock or time.monotonic
        self.state_file = Path(state_file) if state_file else data_dir() / "state.json"
        self.lock = threading.RLock()
        self.tracked: dict[int, Tracked] = {}
        self.applied: str | None = None          # MODE_SAVER | MODE_BALANCED | MODE_MAX | "default"
        self.last_ok = True
        self.logbuf: deque = deque(maxlen=300)   # (время, Msg | str)
        self.unknown_events: deque[dict] = deque()
        self.top_gpu: list[tuple[str, int, float]] = []
        self.last_util: dict[int, float] = {}
        self._hot: dict[int, dict] = {}
        self._asked: set[str] = set()
        self._fail_at: float | None = None
        self._verify_at = 0.0
        self._keep_max = False                    # максимальный выбрали уже при севшей батарее: не понижаем до конца игры
        self._seen_overlay: str | None = None     # что ответила система после нашего последнего переключения
        self._settle_until = -1e9
        self._plugged: bool | None = None         # от сети ли работали при последней проверке
        self._started = False
        self.oc = oc if oc is not None else gpuoc.NullOC()
        self.oc_level = max(0, min(int(store.settings.oc_level), 3))   # уровень в этой сессии (Critical не запоминается)
        self.oc_applied = 0                       # какой уровень реально стоит
        self.oc_error = ""                        # "" | admin | unsupported | failed
        self.oc_offset = 0
        self.oc_stuck = bool(store.settings.oc_dirty)   # сброс не подтверждён (в т.ч. с прошлого запуска): повторяем каждый тик
        self.oc_actual: int | None = None         # смещение, прочитанное из драйвера
        self._foreign_logged: int | None = None
        self._oc_fail_at: float | None = None
        # умный режим
        self.smart_notes: deque[dict] = deque()  # короткие сообщения для окна: {"text", "game_id", "action"}
        self.bat_low = False
        self.battery_probe = smartmod.battery
        self.crash_probe = smartmod.app_crashed_since
        self.tdr_probe = smartmod.driver_reset_since
        self.fan_boost = False
        self._oc_step_at = -1e9
        self._hot_at = -1e9
        self._tdr_at = 0.0
        # кулер: уровень запоминается между запусками; после падения с ручными оборотами сначала возвращаем Авто
        self.fan = fan if fan is not None else fanmod.FanControl(None)
        self.fan_level = max(0, min(int(store.settings.fan_level or 0), 3))
        if self.fan.available and self.fan_level not in self.fan.levels:
            self.fan_level = fanmod.AUTO
        self.fan_applied: int | None = None if store.settings.fan_dirty else fanmod.AUTO
        self.fan_error = ""                       # "" | admin | unsupported | failed
        self.fan_note = ""                        # "hot": сам вернулся в Авто из-за нагрева
        self._fan_fail_at: float | None = None
        self._fan_check_at = 0.0
        self._oc_blind_at: float | None = None    # с какого момента видеокарта не отдаёт температуру
        self._fan_blind_at: float | None = None
        self._pause_retry_at = 0.0
        self._oc_read = False
        self._oc_seen = False                     # драйвер показал наше смещение (часть драйверов всегда отвечает 0)
        self._oc_drop_at = -1e9                   # когда драйвер в прошлый раз сам снял наш разгон
        self._closed_at: float | None = None      # когда закрылась последняя игра (None: сбрасывать нечего)
        self.low_battery_events: deque[int] = deque()   # окну: показать большое предупреждение, внутри процент заряда
        self._battery_warned = False
        self._oc_in_game = False
        self._snap: dict | None = None            # последний снимок для окна: отдаём его, пока движок занят
        self._looping = False                     # идёт фоновый опрос: окну хватает списка из последнего шага
        self._procs: list[ProcInfo] | None = None  # список процессов последнего шага (для окна)
        self._temps = temps                       # функция -> (GPU °C | None, CPU °C | None); для тестов
        # несколько учётных записей: управлять железом может только копия в активной незаблокированной сессии
        self.session = session if session is not None else SessionWatch()
        self.paused = False
        self._resume_at: float | None = None
        self._pause_reason: str | None = None
        self._paused_mode: str | None = None

    # ------------------------------------------------------------ журнал
    def _log(self, text: str) -> None:
        self.logbuf.append((time.strftime('%H:%M:%S'), text))
        log.info(text)

    # ------------------------------------------------------------ профили
    def profile_for(self, mode: str) -> Profile:
        if mode == "default":
            return default_profile(self.store.settings)
        s = self.store.settings
        return Profile(mode, MODE_OVERLAY[mode], s.cpu_ac, s.cpu_dc)

    # ------------------------------------------------------------ состояние
    def start(self) -> None:
        with self.lock:
            self._started = True
            st = read_json(self.state_file, {})
            now = self.clock()
            alive = {p.pid: p for p in self._safe_list()}
            for t in st.get("tracked", []):
                try:
                    trk = Tracked(**{k: v for k, v in t.items() if k in {f.name for f in fields(Tracked)}})
                except (TypeError, AttributeError):
                    continue
                p = alive.get(trk.pid)
                if p and abs(p.ctime - trk.ctime) < 2:
                    self.tracked[trk.pid] = trk
                    self._log(tr("Восстановлена игра после перезапуска: {label} (PID {pid})", label=trk.label, pid=trk.pid))
            if st.get("tracked") and not self.tracked:
                self._closed_at = now             # игра закрылась, пока программа не работала
            if self.oc_stuck:                     # прошлый запуск упал или был убит с нашим разгоном: снимаем сразу,
                self._oc_off()                    # а если не выйдет, повторяем каждый тик до подтверждения
            if self.store.settings.clock_dirty and self._clear_cap():   # ограничение частоты от прошлых версий программы
                self.store.settings.clock_dirty = False
                self._save()
            self._log(tr("Мониторинг запущен. GPU: {gpu}", gpu=self.gpu.status))

    def _remember_power(self) -> None:
        """Запоминаем питание до первого своего переключения. Если прошлый запуск не вернул его (сбой, выключение
        компьютера), в системе сейчас стоит наше, и запомненное раньше не трогаем."""
        s = self.store.settings
        if s.orig_saved:
            return
        try:
            limits = self.power.cpu_limits() or (100, 100)
            s.orig_overlay = self.power.current_overlay() or ""
            s.orig_cpu_ac, s.orig_cpu_dc = limits
        except Exception:  # noqa: BLE001
            log.exception("не удалось прочитать питание")
            return
        s.orig_saved = True
        self._save()

    def _save(self) -> None:
        """Настройки на диск. Сбой записи (диск полон, файл занят) не должен мешать управлять железом."""
        try:
            self.store.save()
        except Exception as e:  # noqa: BLE001
            log.warning("не удалось сохранить настройки: %s", e)

    def _save_state(self) -> None:
        try:
            atomic_write_json(self.state_file, {
                "applied": self.applied,
                "tracked": [asdict(t) for t in self.tracked.values()],
                "saved": time.time(),
            })
        except Exception as e:  # noqa: BLE001
            log.warning("не удалось сохранить состояние: %s", e)

    def _safe_list(self) -> list[ProcInfo]:
        try:
            return self.lister()
        except Exception as e:  # noqa: BLE001
            log.warning("список процессов: %s", e)
            return []

    # ------------------------------------------------------------ сопоставление
    def _index(self):
        paths: dict[str, tuple[str, str]] = {}
        names: dict[str, tuple[str, str]] = {}
        for g in self.store.games.values():
            if not g.enabled:
                continue
            for exe in g.exes:
                paths[os.path.normcase(exe)] = (g.name, g.id)
                names[win_basename(exe).lower()] = (g.name, g.id)
        return paths, names

    def _match_known(self, p: ProcInfo, paths, names) -> tuple[str, str] | None:
        if p.exe:
            return paths.get(os.path.normcase(p.exe))
        return names.get(p.name.lower())  # нет доступа к пути, сверяем по имени

    def _excluded(self, p: ProcInfo) -> bool:
        if self.store.is_excluded(p.name):
            return True
        if sys.platform != "win32":
            return bool(p.exe) and p.exe.startswith(SYSTEM_DIRS_LINUX) and not os.path.basename(p.exe).startswith("wine")
        root = os.environ.get("SystemRoot", r"C:\Windows")
        return bool(p.exe) and os.path.normcase(p.exe).startswith(os.path.normcase(root) + os.sep)

    # ------------------------------------------------------------ главный шаг
    RESUME_GRACE_SEC = 3.0                        # после возврата в сессию даём другой копии вернуть свои настройки

    def _session_gate(self, now: float) -> bool:
        """False — сейчас ничего не трогаем: сессия заблокирована/фоновая или только что вернулись в неё."""
        try:
            active = self.session.active()
        except Exception:  # noqa: BLE001
            active = True
        if not active:
            reason = getattr(self.session, "reason", "")
            if not self.paused or reason != self._pause_reason:     # заблокировал -> вошёл другой: меняем режим паузы
                self._pause(reason)
                self._pause_retry_at = now + 5
            elif now >= self._pause_retry_at:
                self._pause_retry_at = now + 5
                self._release_hardware()                                # с первого раза не снялось: повторяем
            return False
        if self.paused:
            self.paused = False
            self._pause_reason = None
            self._paused_mode = None
            self._resume_at = now + self.RESUME_GRACE_SEC
            self._log(tr("Сессия снова активна: PlayBoosted продолжает работу"))
        if self._resume_at is not None:
            if now < self._resume_at:
                return False
            self._resume_at = None
            self.applied = None                   # заново ставим свои настройки поверх чужих
            self.fan_applied = None if self.fan.available else self.fan_applied
            self._fail_at = self._oc_fail_at = self._fan_fail_at = None
        return True

    def _pause(self, reason: str) -> None:
        """Наша сессия неактивна: снимаем разгон и прочее своё и замираем.
        Экран просто заблокирован (никто другой не вошёл) — экономный режим, чтобы ноутбук не шумел, пока тебя нет.
        Работает другой пользователь — обычные настройки Windows: наши ему ни к чему."""
        first = not self.paused
        self.paused = True
        self._pause_reason = reason
        self._resume_at = None
        if first:
            self._release_hardware()
            self.fan_boost = False
        mode = MODE_SAVER if reason == "locked" else "default"
        if mode != self._paused_mode:
            if not session_ending():
                self._apply(mode)
            self._paused_mode = mode
            self._log(tr("Экран заблокирован: PlayBoosted на паузе, включён экономный режим") if mode == MODE_SAVER else
                      tr("Сейчас работает другой пользователь: PlayBoosted на паузе, обычные настройки компьютера возвращены"))
        self.applied = None                       # после возврата ставим свои настройки заново

    def _release_hardware(self) -> None:
        """Снять свой разгон и вернуть кулер в «Авто». Что уже снято, не трогаем."""
        if self.oc_applied or self.oc_stuck:
            self._oc_off(log_it=False)
        if self.fan.available and self.fan_applied != fanmod.AUTO:
            if self.fan.apply(fanmod.AUTO) == fanmod.OK:
                self.fan_applied = fanmod.AUTO
                self.store.settings.fan_dirty = False
                self._save()

    def _sample_gpu(self) -> dict[int, float]:
        if self.paused or not self.store.settings.live_detect:
            return {}
        try:
            return self.gpu.sample()
        except Exception as e:  # noqa: BLE001
            log.warning("gpu sample: %s", e)
            return {}

    def tick(self, util: dict[int, float] | None = None) -> None:
        if util is None:
            util = self._sample_gpu()             # до блокировки: видеокарта может отвечать секунду, окно ждать не должно
        with self.lock:
            now = self.clock()
            if not self._session_gate(now):
                return
            self._procs = self._safe_list()
            procs = {p.pid: p for p in self._procs}
            s = self.store.settings
            changed = False

            # 1. забываем закрытые процессы
            for pid, t in list(self.tracked.items()):
                p = procs.get(pid)
                if p is None or abs(p.ctime - t.ctime) > 2:
                    del self.tracked[pid]
                    changed = True
                    self._log(tr("Игра закрыта: {label} (PID {pid})", label=t.label, pid=pid))
                    self._smart_game_closed(t)
                    self._closed_at = now

            # 2. игры из списка: запоминаем сразу. Название подтягиваем из списка на каждом шаге,
            #    поэтому переименование и удаление игры из списка действуют на уже запущенный процесс
            paths, names = self._index()
            for pid, p in procs.items():
                hit = self._match_known(p, paths, names) if (paths or names) else None
                t = self.tracked.get(pid)
                if hit:
                    label, gid = hit
                    if t is None:
                        self.tracked[pid] = Tracked(pid, p.ctime, p.name, p.exe, "known", label, time.time(), gid)
                        changed = True
                        self._log(tr("Запущена игра из списка: {label} (PID {pid})", label=label, pid=pid))
                    elif (t.label, t.reason, t.game_id) != (label, "known", gid):
                        t.label, t.reason, t.game_id = label, "known", gid
                        changed = True
                elif t is not None and t.reason == "known":
                    del self.tracked[pid]       # игру убрали из списка или выключили «Отслеживать»
                    changed = True
                    self._log(tr("Игра больше не отслеживается: {label} (PID {pid})", label=t.label, pid=pid))

            # 3. неизвестные: по устойчивой нагрузке 3D-движка GPU
            self.last_util = util
            self.top_gpu = sorted(
                ((procs[pid].name, pid, u) for pid, u in util.items() if pid in procs and u >= 1.0),
                key=lambda x: -x[2])[:5]
            if s.live_detect:
                changed |= self._live(procs, util, now)

            self._after_game(now)
            self._battery_warning()
            # 4. умный режим: батарея, перегрев, сбои драйвера
            self._smart_tick(now)
            # 5. режим питания
            self._update_power(now)
            self._sync_oc(now)
            self._sync_fan(now)
            if changed:
                self._save_state()

    def _after_game(self, now: float) -> None:
        """Все игры закрыты: максимальный режим сменяется сбалансированным, разгон снимается полностью, чтобы
        компьютер перестал шуметь. Экономный не трогаем. Новый выбор человека отменяет сброс."""
        if self.tracked:
            self._closed_at = None
        if self._closed_at is None or now - self._closed_at < AFTER_GAME_SEC:
            return
        self._closed_at = None
        if self.store.settings.mode == MODE_MAX:
            self._choose(MODE_BALANCED)
            self._fail_at = None
            self._log(tr("Игра закрыта: включён сбалансированный режим, разгон снят"))

    def _battery_warning(self) -> None:
        """Заряд упал ниже 20%: одно большое предупреждение за разрядку (до следующего подключения к сети)."""
        try:
            bat = self.battery_probe()
        except Exception:  # noqa: BLE001
            return
        if bat is None:
            return
        if bat[0]:
            self._battery_warned = False
        elif smartmod.low_battery(bat) and not self._battery_warned:
            self._battery_warned = True
            self.low_battery_events.append(int(bat[1]))
            self._log(tr("Осталось мало заряда: {p}%", p=int(bat[1])))

    def _live(self, procs, util, now) -> bool:
        s = self.store.settings
        changed = False
        for pid, u in util.items():
            p = procs.get(pid)
            if p is None or pid in self.tracked or self._excluded(p):
                continue
            if u >= s.gpu_threshold:
                h = self._hot.get(pid)
                if h is None or abs(h["ctime"] - p.ctime) > 2 or now - h["last"] > GRACE_SEC + s.poll_interval:
                    h = self._hot[pid] = {"first": now, "last": now, "ctime": p.ctime}
                h["last"] = now
                if h["last"] - h["first"] >= s.gpu_hold_sec:
                    label = os.path.splitext(p.name)[0]
                    self.tracked[pid] = Tracked(pid, p.ctime, p.name, p.exe, "gpu", label, time.time())
                    self._hot.pop(pid, None)
                    changed = True
                    self._log(tr("Пойман по нагрузке GPU: {name} (PID {pid}, {u}%)", name=p.name, pid=pid, u=f"{u:.0f}"))
                    key = (p.exe or p.name).lower()
                    if (s.smart or s.ask_unknown) and key not in self._asked:
                        self._asked.add(key)
                        # умный режим: окно добавит игру в список само, без вопроса
                        self.unknown_events.append({"name": label, "exe": p.exe, "proc": p.name, "auto": bool(s.smart)})
        for pid in [k for k, h in self._hot.items() if pid_dead(k, procs) or now - h["last"] > 3 * (GRACE_SEC + s.poll_interval)]:
            self._hot.pop(pid, None)
        return changed

    # ------------------------------------------------------------ питание
    def desired_mode(self) -> str:
        """Какой режим должен стоять: выбранный человеком. Запуск игры его не меняет; единственное исключение —
        умный режим: игра в максимальном, а батарея на исходе."""
        mode = self.store.settings.mode
        if not self.tracked:
            self._keep_max = False
        elif mode == MODE_MAX and self.store.settings.smart and self.bat_low and not self._keep_max:
            return MODE_BALANCED
        return mode

    def _choose(self, mode: str) -> None:
        """Человек выбрал режим, у нас или в самой системе: он запоминается и действует до следующего выбора."""
        self.store.settings.mode = mode
        self._closed_at = None
        self._keep_max = mode == MODE_MAX and self.bat_low and bool(self.tracked)
        if mode != MODE_MAX and self.oc_level:    # разгон работает только в максимальном: снимается, ручка на OFF
            self.oc_level = 0
            self.store.settings.oc_level = 0
        self._save()

    def _power_source_changed(self) -> bool:
        try:
            bat = self.battery_probe()
        except Exception:  # noqa: BLE001
            bat = None
        plugged = None if bat is None else bat[0]
        changed = self._plugged is not None and plugged is not None and plugged != self._plugged
        if plugged is not None:
            self._plugged = plugged
        return changed

    def _update_power(self, now: float) -> None:
        if session_ending() or self.paused or self._resume_at is not None:
            return                      # идёт выход/перезагрузка: powercfg запускать нельзя
        # сеть <-> батарея: Windows хранит режим отдельно для каждой, а в Linux у них разный лимит процессора
        need = not self.last_ok                   # прошлое переключение не удалось: пробуем снова
        if self._power_source_changed():
            need = True
            self._settle_until = now + SETTLE_SEC
        if not need and self.applied in MODES and now >= self._verify_at:
            self._verify_at = now + self.power.verify_sec
            need = self._follow_system(now)
        want = self.desired_mode()
        if not need and want == self.applied:
            return
        if self._fail_at is not None and now - self._fail_at < RETRY_APPLY_SEC:
            return
        self._apply(want, now)

    def _follow_system(self, now: float) -> bool:
        """Режим поменяли в самой системе: принимаем его, а не возвращаем свой.
        Сравниваем с тем, что система ответила сразу после нашего переключения: если она наш режим не приняла
        (на части планов Windows такое бывает), это не выбор человека. True — надо поставить наш режим заново."""
        cur = self.power.current_overlay()
        if cur is None:
            return False
        expected = MODE_OVERLAY[self.applied]
        changed = cur != expected and self._seen_overlay is not None and cur != self._seen_overlay
        self._seen_overlay = cur
        mode = OVERLAY_MODE.get(cur)
        if not changed or mode is None:
            return False
        if now < self._settle_until:
            return True
        self._choose(mode)
        self.applied = mode                       # он уже стоит, переключать нечего
        self.store.settings.orig_overlay = cur    # человек выбрал его в системе: при выходе оставим
        self._save()
        self._save_state()
        self._log(tr("Режим питания поменяли в системе: {mode}", mode=self.MODE_NAMES()[mode]))
        return False

    @staticmethod
    def MODE_NAMES() -> dict:  # noqa: N802
        return {MODE_SAVER: tr("Экономный"), MODE_BALANCED: tr("Сбалансированный"),
                MODE_MAX: tr("Максимальная производительность")}

    def _apply(self, mode: str, now: float | None = None) -> bool:
        self._remember_power()
        prof = self.profile_for(mode)
        ok, msg = self.power.apply(prof)
        now = self.clock() if now is None else now
        if ok:
            if self.applied != mode or not self.last_ok:
                word = self.MODE_NAMES().get(mode, tr("обычный"))
                self._log(tr("Режим: {mode} → {profile}", mode=word, profile=prof.describe()))
            if getattr(self.power, "no_performance", False) and prof.overlay == OVERLAY_PERFORMANCE \
                    and self.applied != mode:
                self._log(tr("Этот компьютер не умеет максимальный режим питания: поставлен сбалансированный"))
            self.applied = mode
            self.last_ok = True
            self._fail_at = None
            self._verify_at = now + self.power.verify_sec
            self._seen_overlay = self.power.current_overlay()
            self._save_state()
        else:
            if self.last_ok:
                self._log(tr("ОШИБКА переключения питания: {msg}", msg=msg))
            self.last_ok = False
            self._fail_at = now
        return ok

    def set_mode(self, mode: str) -> None:
        """MODE_SAVER | MODE_BALANCED | MODE_MAX. Применяется сразу, в том числе во время игры."""
        if mode not in MODES:
            raise ValueError(mode)
        with self.lock:
            self._choose(mode)
            self._fail_at = None
            self._log(tr("Выбран режим: {mode}", mode=self.MODE_NAMES()[mode]))
            self._update_power(self.clock())
            self._sync_oc(self.clock())

    def reapply(self) -> None:
        """После смены лимитов CPU в настройках."""
        with self.lock:
            self._fail_at = None
            if self.applied:
                self._apply(self.applied)

    def shutdown(self) -> None:
        with self.lock:
            if self.oc_applied or self.oc_stuck or self.store.settings.oc_dirty:
                self._oc_off(log_it=False)            # наш разгон всегда снимается при закрытии программы
            if self.fan.available and (self.fan_applied != fanmod.AUTO or self.store.settings.fan_dirty):
                if self.fan.apply(fanmod.AUTO) == fanmod.OK:  # кулер при закрытии программы возвращается в Авто
                    self.fan_applied = fanmod.AUTO
                    self.store.settings.fan_dirty = False
                    self._save()
            if self.store.settings.restore_on_exit and self.applied is not None and not session_ending():
                if self._apply("default"):
                    self.store.settings.orig_saved = False       # вернули: при следующем запуске запомним заново
                    self._save()
                self._log(tr("Выход: возвращён прежний режим питания"))
            self.tracked.clear()
            self._save_state()

    # ------------------------------------------------------------ разгон GPU
    def want_oc(self) -> int:
        """Разгон работает только в максимальном режиме (поворот крутилки сам его включает). В умном режиме для
        запущенной игры ставится запомненный для неё уровень (не выше того, что она выдержала)."""
        s = self.store.settings
        if self.oc_error in ("notemp", "dropped") or (s.smart and (self.bat_low or self.oc_error == "hot")):
            return 0
        if self.desired_mode() != MODE_MAX:
            return 0
        if self._oc_in_game and not self.tracked:     # Critical ставили для игры, а она закрыта
            self._oc_in_game = False
            self.oc_level = 0
        if s.mode == MODE_MAX and self.oc_level:
            return self.oc_level
        lv = 0
        if s.smart:
            for g in self._smart_games():
                if g.oc_level > 0:
                    lv = max(lv, min(g.oc_level, g.oc_ceiling))
        return lv

    # ------------------------------------------------------------ умный режим
    def _smart_games(self):
        """Игры из списка, которые сейчас запущены и которые умный режим может трогать."""
        out, seen = [], set()
        for t in self.tracked.values():
            g = self.store.games.get(t.game_id) if t.game_id else None
            if g is not None and not g.smart_off and g.id not in seen:
                seen.add(g.id)
                out.append(g)
        return out

    def _note(self, text: str, game_id: str = "", action: str = "") -> None:
        self._log(text)
        self.smart_notes.append({"text": text, "game_id": game_id, "action": action})

    def _lower_ceiling(self, games, level: int) -> None:
        for g in games:
            g.oc_ceiling = max(0, min(g.oc_ceiling, level))
            if g.oc_level > g.oc_ceiling:
                g.oc_level = g.oc_ceiling
        self._save()

    def _step_down(self, now: float, why: str, temp: int | None = None) -> None:
        """Разгон на ступень ниже и запомнить этот потолок для запущенных игр."""
        if now - self._oc_step_at < 45 or self.oc_applied <= 0:
            return
        self._oc_step_at = now
        new = self.oc_applied - 1
        games = self._smart_games()
        self._lower_ceiling(games, new)
        if self.oc_level > new:
            self.oc_level = new
            self.store.settings.oc_level = min(new, 3)
            self._save()
        name = gpuoc.LEVEL_NAMES.get(new, "Off") if new else tr("выкл")
        gid = games[0].id if games else ""
        if why == "hot":
            self._note(tr("Видеокарта нагрелась до {t}°C: разгон снижен до {name} и запомнен для этой игры",
                          t=temp, name=name), gid, "leave")
        else:
            self._note(tr("Драйвер видеокарты дал сбой при разгоне: разгон снижен до {name} и запомнен для этой игры",
                          name=name), gid, "leave")

    def _smart_game_closed(self, t: Tracked) -> None:
        """Игра закрылась при включённом разгоне: если она упала или упал драйвер, в следующий раз ступень ниже."""
        s = self.store.settings
        if not s.smart or not t.game_id or self.oc_applied <= 0:
            return
        g = self.store.games.get(t.game_id)
        if g is None or g.smart_off:
            return
        try:
            crashed = self.crash_probe(60, t.exe) or self.tdr_probe(60)
        except Exception:  # noqa: BLE001
            crashed = False
        if crashed:
            self._lower_ceiling([g], self.oc_applied - 1)
            self._note(tr("{name} вылетела при разгоне: в следующий раз разгон для неё будет ступенью ниже",
                          name=g.name), g.id, "leave")

    def _smart_tick(self, now: float) -> None:
        s = self.store.settings
        if not s.smart:
            self.bat_low = False
            return
        # батарея
        try:
            low = smartmod.low_battery(self.battery_probe())
        except Exception:  # noqa: BLE001
            low = False
        if low != self.bat_low:
            self.bat_low = low
            self._keep_max = False
            self._note(tr("Батарея садится: в игре вместо максимального режима сбалансированный, разгон снят") if low
                       else tr("Батарея больше не садится: в игре снова выбранный режим"))
        # после перегрева: разгон по памяти игры возвращается, когда остыло и прошло 2 минуты (или игра закрыта)
        if self.oc_error == "hot":
            try:
                t = self.oc.temperature() if hasattr(self.oc, "temperature") else None
            except Exception:  # noqa: BLE001
                t = None
            if (t is None or t < OC_COOL_C) and (not self.tracked or (t is not None and now - self._hot_at >= 120)):
                self.oc_error = ""
        # сбой драйвера во время игры с разгоном
        if self.oc_applied > 0 and now - self._tdr_at >= 15:
            self._tdr_at = now
            try:
                if self.tdr_probe(20):
                    self._step_down(now, "driver")
            except Exception:  # noqa: BLE001
                pass

    def _clear_cap(self) -> bool:
        try:
            return bool(self.oc.set_clock_cap(0))
        except Exception:  # noqa: BLE001
            return False

    def set_smart(self, on: bool) -> None:
        with self.lock:
            self.store.settings.smart = bool(on)
            self._save()
            if not on:
                self.bat_low = False
                self.fan_boost = False
            self._log(tr("Умный режим включён") if on else tr("Умный режим выключен: программа работает по-старому"))
            now = self.clock()
            self._update_power(now)
            self._sync_oc(now)
            self._sync_fan(now)

    def leave_game_alone(self, game_id: str) -> str:
        """«Не трогай эту игру»: умный режим её больше не касается, его решения для неё отменяются."""
        with self.lock:
            g = self.store.games.get(game_id)
            if g is None:
                return ""
            g.smart_off = True
            g.oc_ceiling = 4
            self._save()
            self._log(tr("{name}: умный режим больше не трогает эту игру", name=g.name))
            now = self.clock()
            self._update_power(now)
            self._sync_oc(now)
            return g.name

    def _oc_off(self, log_it: bool = True) -> bool:
        """Снять разгон. Считаем его снятым ТОЛЬКО после подтверждения; иначе состояние «stuck» и повторы."""
        try:
            ok = self.oc.reset() is not False
        except Exception:  # noqa: BLE001
            log.exception("oc reset")
            ok = False
        if not ok:
            if self.oc_error != "stuck":
                self._log(tr("ВНИМАНИЕ: разгон GPU не удалось снять, повторяю. Если не поможет, перезагрузите компьютер"))
            self.oc_error = "stuck"
            self.oc_stuck = True
            return False
        if (self.oc_applied or self.oc_stuck) and log_it:
            self._log(tr("Разгон GPU снят"))
        if self.oc_error == "stuck":
            self.oc_error = ""
        if self.store.settings.oc_dirty:
            self.store.settings.oc_dirty = False
            self._save()
        self.oc_stuck = False
        self.oc_applied = 0
        self.oc_offset = 0
        return True

    def _read_actual(self) -> int | None:
        try:
            fn = getattr(self.oc, "current_offset", None)
            return fn() if fn is not None else None
        except Exception:  # noqa: BLE001
            return None

    def _sync_oc(self, now: float) -> None:
        if self.paused or self._resume_at is not None:
            return
        if self.oc_applied:                          # предохранитель: перегрев снимает разгон до ручного включения
            try:
                t = self.oc.temperature() if hasattr(self.oc, "temperature") else None
            except Exception:  # noqa: BLE001
                t = None
            self._oc_blind_at = None if t is not None else (now if self._oc_blind_at is None else self._oc_blind_at)
            if self._oc_blind_at is not None and now - self._oc_blind_at >= BLIND_SEC:
                self._oc_blind_at = None
                if self._oc_off(log_it=False):
                    self.oc_level = 0
                    self.store.settings.oc_level = 0
                    self._save()
                    self.oc_error = "notemp"
                    self._log(tr("Разгон GPU снят: видеокарта не отдаёт температуру, защита от перегрева не работает"))
                return
            if (t is not None and self.store.settings.smart and self.oc_applied >= 2
                    and smartmod.STEP_DOWN_C <= t < gpuoc.TEMP_LIMIT_C):
                self._step_down(now, "hot", t)
            if t is not None and t >= gpuoc.TEMP_LIMIT_C:
                if self.store.settings.smart:
                    self._lower_ceiling(self._smart_games(), self.oc_applied - 1)
                self._oc_off(log_it=False)
                self.oc_level = 0
                self.store.settings.oc_level = 0
                self._save()
                self.oc_error = "hot"
                self._hot_at = now
                self._log(tr("Разгон GPU снят: видеокарта нагрелась до {t}°C (предел {lim}°C)", t=t, lim=gpuoc.TEMP_LIMIT_C))
                return
        else:
            self._oc_blind_at = None
        want = self.want_oc()
        if want or self.oc_applied or self.oc_stuck or self.tracked or not self._oc_read:
            self._oc_read = True                     # без игры и разгона видеокарту не опрашиваем: пусть спит
            self.oc_actual = self._read_actual()     # что реально стоит в драйвере (None = драйвер не сообщает)
        if want == 0:
            if self.oc_applied or self.oc_stuck:
                if self._oc_off():
                    self.oc_actual = self._read_actual()
            elif self.oc_actual not in (0, None) and self._foreign_logged != self.oc_actual:
                # смещение поставили не мы (MSI Afterburner и т.п.): чужую настройку не трогаем, только сообщаем
                self._foreign_logged = self.oc_actual
                self._log(tr("В драйвере стоит смещение частоты GPU {mhz} МГц, заданное другой программой. PlayBoosted его не трогает",
                             mhz=self.oc_actual))
            self._oc_fail_at = None
            return
        if self.oc_applied and self.oc_actual not in (0, None):
            self._oc_seen = True
        if self.oc_applied and self.oc_offset > 0 and self.oc_actual == 0 and self._oc_seen and not self.oc_stuck:
            # драйвер сам снял разгон (сон, перезапуск драйвера) или его сняла другая программа
            again = now - self._oc_drop_at < OC_DROP_SEC
            self._oc_drop_at = now
            self.oc_applied = self.oc_offset = 0
            self._oc_seen = False
            if again:                                # снимает раз за разом: не воюем
                if self._oc_off(log_it=False):
                    self.oc_error = "dropped"
                    self.oc_level = 0
                    self.store.settings.oc_level = 0
                    self._save()
                self._log(tr("Разгон GPU снова снят драйвером или другой программой: больше не включаю, поставьте его заново"))
                return
            self._log(tr("Драйвер видеокарты снял разгон (сон или перезапуск драйвера): включаю заново"))
        if want == self.oc_applied and not self.oc_stuck:
            return
        if self._oc_fail_at is not None and now - self._oc_fail_at < RETRY_APPLY_SEC * 3:
            return
        try:                                         # горячую видеокарту не разгоняем даже на секунду
            t = self.oc.temperature() if hasattr(self.oc, "temperature") else None
        except Exception:  # noqa: BLE001
            t = None
        if t is not None and t >= (OC_COOL_C if self.oc_error == "hot" else gpuoc.TEMP_LIMIT_C):
            if self.oc_error != "hot":
                self._log(tr("Разгон GPU подождёт: видеокарта нагрета до {t}°C", t=t))
            self.oc_error, self._hot_at = "hot", now
            return
        pct = gpuoc.LEVEL_PERCENT[want]
        if not self.store.settings.oc_dirty:         # метка на диск ДО разгона: после падения будем знать, что снимать
            self.store.settings.oc_dirty = True
            self._save()
        code, off = self.oc.apply(pct)
        if code == gpuoc.OK:
            self.oc_applied, self.oc_offset, self.oc_error, self._oc_fail_at = want, off, "", None
            self._oc_seen = False
            self.oc_stuck = False
            self._log(tr("Разгон GPU: {name} +{pct}% (+{mhz} МГц)", name=gpuoc.LEVEL_NAMES[want], pct=pct, mhz=off))
        else:
            self.oc_applied, self.oc_error, self._oc_fail_at = 0, code, now
            if code not in (gpuoc.NO_ADMIN, gpuoc.UNSUPPORTED, gpuoc.LOCKED):
                self.oc_stuck = True                 # непонятный сбой: частота могла измениться, снимаем с проверкой
            else:
                self.store.settings.oc_dirty = False
                self._save()
            self._log({gpuoc.NO_ADMIN: tr("Разгон GPU: нужны права администратора"),
                       gpuoc.UNSUPPORTED: tr("Разгон GPU не поддерживается этой видеокартой или драйвером"),
                       gpuoc.LOCKED: tr("Разгон GPU заблокирован производителем ноутбука или драйвером (допустимое смещение 0 МГц)")
                       }.get(code, tr("Разгон GPU не удалось включить")))

    # ------------------------------------------------------------ кулер
    def set_fan_level(self, level: int) -> None:
        with self.lock:
            self.fan_level = max(0, min(int(level), 3))
            self.store.settings.fan_level = self.fan_level
            self._save()
            self.fan_error = ""
            self.fan_note = ""
            self._fan_fail_at = None
            self._sync_fan(self.clock())

    def _read_temps(self, cpu: bool = True) -> tuple[float | None, float | None]:
        """(GPU °C | None, CPU °C | None). None = не прочиталось."""
        try:
            if self._temps is not None:
                return self._temps()
        except Exception:  # noqa: BLE001
            return None, None
        gt = ct = None
        try:
            gt = self.oc.temperature() if hasattr(self.oc, "temperature") else None
        except Exception:  # noqa: BLE001
            pass
        try:
            if cpu and sys.platform.startswith("linux"):
                from . import linux
                ct = linux.cpu_temp()
        except Exception:  # noqa: BLE001
            pass
        return gt, ct

    @staticmethod
    def _overheat(gpu: float | None, cpu: float | None) -> tuple[str, float] | None:
        """Перегрев для ручных «Низкий»/«Средний»: (что, °C) или None."""
        if gpu is not None and gpu >= fanmod.SAFE_GPU_C:
            return "GPU", gpu
        if cpu is not None and cpu >= fanmod.SAFE_CPU_C:
            return "CPU", cpu
        return None

    def _sync_fan(self, now: float) -> None:
        if not self.fan.available or self.paused or self._resume_at is not None:
            return
        want = self.fan_level
        if self.store.settings.smart and want == fanmod.AUTO and fanmod.MAX in self.fan.levels:
            playing = bool(self.tracked)
            gt = self._read_temps(cpu=False)[0] if playing else None      # без игры видеокарту не будим
            if playing and gt is not None and gt >= smartmod.FAN_BOOST_C and not self.fan_boost:
                self.fan_boost = True
                self._log(tr("Игра, видеокарта {t}°C: кулер на максимум, пока не остынет", t=round(gt)))
            elif self.fan_boost and (not playing or gt is None or gt <= smartmod.FAN_CALM_C):
                self.fan_boost = False
                self._log(tr("Остыло: кулер снова в «Авто»"))
            if self.fan_boost:
                want = fanmod.MAX
        elif self.fan_boost:
            self.fan_boost = False
        if want not in (fanmod.LOW, fanmod.MEDIUM):
            self._fan_blind_at = None
        else:
            gpu, cpu = self._read_temps()
            hot = self._overheat(gpu, cpu)
            blind = gpu is None and (cpu is None or getattr(self.fan, "on_gpu", False))
            self._fan_blind_at = None if not blind else (now if self._fan_blind_at is None else self._fan_blind_at)
            if blind and now - self._fan_blind_at >= BLIND_SEC:
                self._fan_blind_at = None
                self._log(tr("Кулер переключён в «Авто»: температуры не читаются, защита от перегрева не работает"))
                self.fan_level = want = fanmod.AUTO
                self.store.settings.fan_level = fanmod.AUTO
                self._save()
                self.fan_note = "notemp"
            elif hot:
                what, t = hot
                self._log(tr("Кулер переключён в «Авто»: {what} нагрелся до {t}°C", what=what, t=round(t)))
                self.fan_level = want = fanmod.AUTO
                self.store.settings.fan_level = fanmod.AUTO
                self._save()
                self.fan_note = "hot"
        if want == self.fan_applied:
            if want != fanmod.AUTO and now - self._fan_check_at >= 10:
                self._fan_check_at = now
                if self.fan.drifted(want):          # прошивка ноутбука перебила наши обороты: ставим снова
                    self.fan_applied = None
            if want == self.fan_applied:
                return
        if self._fan_fail_at is not None and now - self._fan_fail_at < 30:
            return
        if want != fanmod.AUTO and not self.store.settings.fan_dirty:
            self.store.settings.fan_dirty = True      # метка на диск ДО смены оборотов
            self._save()
        code = self.fan.apply(want)
        if code == fanmod.OK:
            if want != self.fan_applied or self.fan_error:
                self._log(tr("Кулер: {name}", name=self.FAN_NAMES()[want]))
            self.fan_applied, self.fan_error, self._fan_fail_at = want, "", None
            self._fan_check_at = now
            if want == fanmod.AUTO and self.store.settings.fan_dirty:
                self.store.settings.fan_dirty = False
                self._save()
        else:
            if code != self.fan_error:
                self._log({fanmod.NO_ADMIN: tr("Кулер: нужны права администратора"),
                           fanmod.UNSUPPORTED: tr("Кулер: этот компьютер не даёт менять обороты")}.get(
                    code, tr("Кулер: не удалось переключить, повторю позже")))
            self.fan_error, self._fan_fail_at = code, now
            if code in (fanmod.NO_ADMIN, fanmod.UNSUPPORTED) and want != fanmod.AUTO and self.fan_applied == fanmod.AUTO:
                self.store.settings.fan_dirty = False   # ничего не поменялось
                self._save()

    @staticmethod
    def FAN_NAMES() -> dict:  # noqa: N802
        return {0: tr("Авто"), 1: tr("Низкий"), 2: tr("Средний"), 3: tr("Максимум")}

    def set_oc_level(self, level: int) -> None:
        with self.lock:
            level = max(0, min(int(level), 4))
            self._closed_at = None                # человек крутит разгон сам: сброс после игры отменяется
            games = self._smart_games() if self.store.settings.smart else []
            for g in games:                       # запоминаем уровень для запущенной игры; ручной выбор главнее
                g.oc_level = min(level, 3)
                g.oc_ceiling = max(g.oc_ceiling, level)
            # уровень, поставленный в игре, остаётся только у неё. Critical не запоминается: он до закрытия игры
            self._oc_in_game = bool(games)
            self.oc_level = level if not games or level == 4 else 0
            self.store.settings.oc_level = min(self.oc_level, 3) if not games else 0
            self._save()
            self.oc_error = ""
            self._oc_fail_at = None
            self._sync_oc(self.clock())

    # ------------------------------------------------------------ снимок для UI
    def snapshot(self) -> dict:
        """Состояние для окна. Пока движок занят железом, отдаём прошлый снимок, чтобы окно не замирало."""
        if not self.lock.acquire(timeout=0.05 if self._snap is not None else -1):
            return dict(self._snap)
        try:
            self._snap = self._snapshot()
            return self._snap
        finally:
            self.lock.release()

    def _snapshot(self) -> dict:
        with self.lock:
            s = self.store.settings
            mode = self.applied if self.applied in MODES else s.mode
            return {
                "setting": s.mode,
                "effective": mode,
                "paused": self.paused,
                "profile": self.profile_for(mode).describe(),
                "tracked": [asdict(t) for t in self.tracked.values()],
                "gpu_status": self.gpu.status,
                "gpu_ok": self.gpu.available,
                "top_gpu": list(self.top_gpu),
                "power_ok": self.last_ok,
                "oc": {"want": self.want_oc(), "applied": self.oc_applied, "offset": self.oc_offset,
                       "error": self.oc_error, "actual": self.oc_actual, "vendor": getattr(self.oc, "vendor", ""),
                       "name": getattr(self.oc, "name", ""), "available": bool(getattr(self.oc, "available", False)),
                       "hint": getattr(self.oc, "hint", "") or "",
                       "level": (self.want_oc() or self.oc_level) if not s.smart or s.mode == MODE_MAX else self.want_oc()},
                "smart": {"on": s.smart, "battery_low": self.bat_low,
                          "fan_boost": self.fan_boost,
                          "game_ids": [t.game_id for t in self.tracked.values() if t.game_id]},
                "fan": {"available": self.fan.available, "name": self.fan.name, "levels": list(self.fan.levels),
                        "level": self.fan_level, "applied": self.fan_applied, "error": self.fan_error,
                        "note": self.fan_note, "hint": self.fan.hint, "rpm": self.fan.rpm() if self.fan.available else []},
                "log": [f"{ts}  {retr(m)}" for ts, m in self.logbuf],
            }

    # ------------------------------------------------------------ для кнопок «+» и «−» на главной
    def candidates(self) -> list[dict]:
        """Запущенные сейчас программы (без системных), по одной записи на exe. Для окна выбора."""
        root = os.path.normcase(os.environ.get("SystemRoot", r"C:\\Windows")) + os.sep
        me = os.getpid()
        with self.lock:
            procs = self._procs if self._looping and self._procs is not None else self._safe_list()
            tracked = {t.pid: t for t in self.tracked.values()}
            util = dict(self.last_util)
        groups: dict[str, dict] = {}
        for p in procs:
            if p.pid == me or p.name.lower() in ("playboosted.exe", "gameboost.exe"):
                continue
            if p.exe and os.path.normcase(p.exe).startswith(root):
                continue
            g = groups.setdefault((p.exe or p.name).lower(),
                                  {"name": p.name, "exe": p.exe, "gpu": 0.0, "pids": [], "tracked": ""})
            g["pids"].append(p.pid)
            g["gpu"] = max(g["gpu"], util.get(p.pid, 0.0))
            if p.pid in tracked:
                g["tracked"] = tracked[p.pid].label
        return list(groups.values())

    def drop_name(self, name: str) -> int:
        """Снять отслеживание всех процессов с этим именем (после «игнорировать»)."""
        n = 0
        with self.lock:
            for pid, t in list(self.tracked.items()):
                if t.name.lower() == name.lower():
                    del self.tracked[pid]
                    self._hot.pop(pid, None)
                    n += 1
            if n:
                self._save_state()
        return n

    def refresh_now(self) -> None:
        """Внеочередной проход, чтобы изменения применились сразу, а не через период опроса."""
        with self.lock:
            self.tick(self.last_util)

    def pop_unknown(self) -> list[dict]:
        with self.lock:
            out = list(self.unknown_events)
            self.unknown_events.clear()
            return out

    def run_loop(self, stop: threading.Event) -> None:
        self.start()
        self._looping = True
        while not stop.is_set():
            try:
                self.tick()
            except Exception:  # noqa: BLE001
                log.exception("tick failed")
            try:
                pause = max(0.5, float(self.store.settings.poll_interval))
            except (TypeError, ValueError):       # поток движка не должен останавливаться: на нём защита от перегрева
                pause = 2.0
            stop.wait(pause)
        # shutdown вызывает владелец


def pid_dead(pid: int, procs: dict) -> bool:
    return pid not in procs

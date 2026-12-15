"""Ядро: следит за процессами, запоминает игры и переключает питание.

Главное правило: игровой режим держится, пока ЖИВ запомненный процесс игры,
а не пока есть нагрузка. Паузы, меню и лёгкие сцены ничего не ломают.
"""
from __future__ import annotations

import logging
import os
import sys
import threading
import time
from collections import deque
from dataclasses import asdict, dataclass
from pathlib import Path

from .config import Store, atomic_write_json, data_dir, read_json, win_basename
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
VERIFY_SEC = 10.0        # как часто сверять фактический режим питания (смена источника питания, сторонний софт)


@dataclass
class Tracked:
    pid: int
    ctime: float
    name: str
    exe: str
    reason: str      # known | gpu
    label: str       # человекочитаемое имя игры
    since: float     # wall-clock
    profile: str = "full"   # full: Best Performance; light: энергосбережение, но CPU без лимита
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
        self.applied: str | None = None          # "game" | "quiet" | "default"
        self.last_ok = True
        self.logbuf: deque = deque(maxlen=300)   # (время, Msg | str)
        self.unknown_events: deque[dict] = deque()
        self.top_gpu: list[tuple[str, int, float]] = []
        self.last_util: dict[int, float] = {}
        self._hot: dict[int, dict] = {}
        self._asked: set[str] = set()
        self._empty_since: float | None = None
        self._fail_at: float | None = None
        self._verify_at = 0.0
        self._ext_logged = -1e9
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
        self._obs: dict[str, smartmod.Observation] = {}
        self.bat_low = False
        self.battery_probe = smartmod.battery
        self.crash_probe = smartmod.app_crashed_since
        self.tdr_probe = smartmod.driver_reset_since
        self.vram = None                          # Windows: видеопамять процессов (создаётся при первом замере)
        self._vram_tried = False
        self.fps_source = None                    # функция pid -> кадры/с (окно даёт её от PresentMon)
        self.refresh_hz: float | None = None      # частота экрана (окно сообщает)
        self.clock_cap = 0                        # ограничение частоты видеокарты для лёгких игр, % (0 = нет)
        self._cap_target = smartmod.CAP_START
        self._cap_at = 0.0
        self._cap_failed = False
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
        s = self.store.settings
        if mode == "game":
            return Profile("game", OVERLAY_PERFORMANCE, s.game_cpu_ac, s.game_cpu_dc)
        if mode == "light":
            return Profile("light", OVERLAY_EFFICIENCY, s.game_cpu_ac, s.game_cpu_dc)
        if mode == "default":
            return Profile("default", OVERLAY_BALANCED, 100, 100)
        return Profile("quiet", OVERLAY_EFFICIENCY, s.quiet_cpu_ac, s.quiet_cpu_dc)

    # ------------------------------------------------------------ состояние
    def start(self) -> None:
        with self.lock:
            self._started = True
            st = read_json(self.state_file, {})
            now = self.clock()
            alive = {p.pid: p for p in self._safe_list()}
            for t in st.get("tracked", []):
                try:
                    trk = Tracked(**t)
                except TypeError:
                    continue
                p = alive.get(trk.pid)
                if p and abs(p.ctime - trk.ctime) < 2:
                    self.tracked[trk.pid] = trk
                    self._log(tr("Восстановлена игра после перезапуска: {label} (PID {pid})", label=trk.label, pid=trk.pid))
            self._empty_since = None if self.tracked else now - 1e9
            if self.oc_stuck:                     # прошлый запуск упал или был убит с нашим разгоном: снимаем сразу,
                self._oc_off()                    # а если не выйдет, повторяем каждый тик до подтверждения
            if self.store.settings.clock_dirty and self._set_cap(0):   # то же для ограничения частоты
                self.store.settings.clock_dirty = False
                self.store.save()
            self._log(tr("Мониторинг запущен. GPU: {gpu}", gpu=self.gpu.status))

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
        paths: dict[str, str] = {}
        names: dict[str, str] = {}
        for g in self.store.games.values():
            if not g.enabled:
                continue
            for exe in g.exes:
                paths[os.path.normcase(exe)] = (g.name, g.profile, g.id)
                names[win_basename(exe).lower()] = (g.name, g.profile, g.id)
        return paths, names

    def _match_known(self, p: ProcInfo, paths, names) -> str | None:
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
        Экран просто заблокирован (никто другой не вошёл) — тихий режим, чтобы ноутбук не шумел, пока тебя нет.
        Работает другой пользователь — обычные настройки Windows: ему наш урезанный процессор ни к чему."""
        first = not self.paused
        self.paused = True
        self._pause_reason = reason
        self._resume_at = None
        if first:
            if self.oc_applied or self.oc_stuck:
                self._oc_off(log_it=False)
            if self.fan.available and self.fan_applied != fanmod.AUTO:
                if self.fan.apply(fanmod.AUTO) == fanmod.OK:
                    self.fan_applied = fanmod.AUTO
                    self.store.settings.fan_dirty = False
                    self.store.save()
            if self.clock_cap or self.store.settings.clock_dirty:
                if self._set_cap(0):
                    self.clock_cap = 0
                    self.store.settings.clock_dirty = False
                    self.store.save()
            self.fan_boost = False
        mode = "quiet" if reason == "locked" else "default"
        if mode != self._paused_mode:
            if not session_ending():
                self._apply(mode)
            self._paused_mode = mode
            self._log(tr("Экран заблокирован: PlayBoosted на паузе, включён тихий режим") if mode == "quiet" else
                      tr("Сейчас работает другой пользователь: PlayBoosted на паузе, обычные настройки компьютера возвращены"))
        self.applied = None                       # после возврата ставим свои настройки заново

    def tick(self) -> None:
        with self.lock:
            now = self.clock()
            if not self._session_gate(now):
                return
            procs = {p.pid: p for p in self._safe_list()}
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

            # 2. игры из списка: запоминаем сразу. Название и профиль подтягиваем из списка на каждом шаге,
            #    поэтому смена профиля «лёгкая/обычная» и удаление игры из списка действуют на уже запущенный процесс
            paths, names = self._index()
            for pid, p in procs.items():
                hit = self._match_known(p, paths, names) if (paths or names) else None
                t = self.tracked.get(pid)
                if hit:
                    label, prof, gid = hit
                    if t is None:
                        self.tracked[pid] = Tracked(pid, p.ctime, p.name, p.exe, "known", label, time.time(), prof, gid)
                        changed = True
                        self._log(tr("Запущена игра из списка: {label} (PID {pid})", label=label, pid=pid))
                    elif (t.label, t.profile, t.reason, t.game_id) != (label, prof, "known", gid):
                        t.label, t.profile, t.reason, t.game_id = label, prof, "known", gid
                        changed = True
                elif t is not None and t.reason == "known":
                    del self.tracked[pid]       # игру убрали из списка или выключили «Отслеживать»
                    changed = True
                    self._log(tr("Игра больше не отслеживается: {label} (PID {pid})", label=t.label, pid=pid))

            # 3. неизвестные: по устойчивой нагрузке 3D-движка GPU
            util: dict[int, float] = {}
            if s.live_detect:
                try:
                    util = self.gpu.sample()
                except Exception as e:  # noqa: BLE001
                    log.warning("gpu sample: %s", e)
            self.last_util = util
            self.top_gpu = sorted(
                ((procs[pid].name, pid, u) for pid, u in util.items() if pid in procs and u >= 1.0),
                key=lambda x: -x[2])[:5]
            if s.live_detect:
                changed |= self._live(procs, util, now)

            # 4. умный режим: батарея, лёгкие игры, сбои драйвера
            self._smart_tick(now)
            # 5. режим питания
            self._update_power(now)
            self._sync_oc(now)
            self._sync_fan(now)
            self._sync_clock_cap(now)
            if changed:
                self._save_state()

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
    def desired_mode(self, now: float | None = None) -> str:
        now = self.clock() if now is None else now
        m = self.store.settings.mode
        if m in ("game", "quiet"):
            return m
        if self.tracked:
            self._empty_since = None
            if self.store.settings.smart and self.bat_low:
                return "light"                    # умный режим: батарея на исходе — всё экономно
            return "game" if any(t.profile != "light" for t in self.tracked.values()) else "light"
        if self._empty_since is None:
            self._empty_since = now
        if self.applied in ("game", "light") and now - self._empty_since < self.store.settings.release_delay_sec:
            return self.applied  # небольшая пауза: игра могла перезапуститься через лаунчер
        return "quiet"

    def _update_power(self, now: float) -> None:
        if session_ending() or self.paused or self._resume_at is not None:
            return                      # идёт выход/перезагрузка: powercfg запускать нельзя
        want = self.desired_mode(now)
        need = want != self.applied
        if not need and now >= self._verify_at:
            self._verify_at = now + VERIFY_SEC
            expected = self.profile_for(want).overlay
            cur = self.power.current_overlay()
            if cur is not None and cur != expected:
                if now - self._ext_logged > 120:
                    self._ext_logged = now
                    self._log(tr("Режим питания изменился (смена сети/батареи или другая программа), возвращаю"))
                need = True
        if not need:
            return
        if self._fail_at is not None and now - self._fail_at < RETRY_APPLY_SEC:
            return
        self._apply(want, now)

    def _apply(self, mode: str, now: float | None = None) -> bool:
        prof = self.profile_for(mode)
        ok, msg = self.power.apply(prof)
        now = self.clock() if now is None else now
        if ok:
            if self.applied != mode or not self.last_ok:
                word = {"game": tr("ИГРОВОЙ"), "light": tr("ЛЁГКИЙ"), "quiet": tr("ТИХИЙ")}.get(mode, tr("обычный"))
                self._log(tr("Режим: {mode} → {profile}", mode=word, profile=prof.describe()))
            self.applied = mode
            self.last_ok = True
            self._fail_at = None
            self._verify_at = now + VERIFY_SEC
            self._save_state()
        else:
            if self.last_ok:
                self._log(tr("ОШИБКА переключения питания: {msg}", msg=msg))
            self.last_ok = False
            self._fail_at = now
        return ok

    def set_mode(self, mode: str) -> None:
        """auto | game | quiet. Применяется сразу."""
        with self.lock:
            self.store.settings.mode = mode
            if mode != "game" and self.oc_level:      # «Авто» или «Тихий»: разгон снимается, ручка встаёт на OFF
                self.oc_level = 0
                self.store.settings.oc_level = 0
            self.store.save()
            self._fail_at = None
            self._log({"auto": tr("Режим: авто"), "game": tr("Режим: принудительно игровой"),
                       "quiet": tr("Режим: принудительно тихий")}[mode])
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
            if self.clock_cap or self.store.settings.clock_dirty:
                if self._set_cap(0):                  # и ограничение частоты для лёгких игр тоже
                    self.clock_cap = 0
                    self.store.settings.clock_dirty = False
                    self.store.save()
            if self.fan.available and (self.fan_applied != fanmod.AUTO or self.store.settings.fan_dirty):
                if self.fan.apply(fanmod.AUTO) == fanmod.OK:  # кулер при закрытии программы возвращается в Авто
                    self.fan_applied = fanmod.AUTO
                    self.store.settings.fan_dirty = False
                    self.store.save()
            if self.store.settings.restore_on_exit and self.applied is not None and not session_ending():
                self._apply("default")
                self._log(tr("Выход: возвращён обычный режим питания"))
            self.tracked.clear()
            self._save_state()

    # ------------------------------------------------------------ разгон GPU
    def want_oc(self) -> int:
        """Разгон работает в режиме «Игра» (поворот крутилки сам его включает). В умном режиме ещё и в «Авто»:
        для запущенной игры ставится запомненный для неё уровень (не выше того, что она выдержала)."""
        s = self.store.settings
        if s.smart and (self.bat_low or self.oc_error == "hot"):
            return 0
        if s.mode == "game":
            return self.oc_level
        if s.smart and s.mode == "auto":
            lv = 0
            for g in self._smart_games():
                if g.oc_level > 0:
                    lv = max(lv, min(g.oc_level, g.oc_ceiling))
            return lv
        return 0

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
        self.store.save()

    def _step_down(self, now: float, why: str, temp: int | None = None) -> None:
        """Разгон на ступень ниже и запомнить этот потолок для запущенных игр."""
        if now - self._oc_step_at < 45 or self.oc_applied <= 0:
            return
        self._oc_step_at = now
        new = self.oc_applied - 1
        games = self._smart_games()
        self._lower_ceiling(games, new)
        if self.store.settings.mode == "game":
            self.oc_level = new
            self.store.settings.oc_level = min(new, 3)
            self.store.save()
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

    def _vram_now(self) -> dict[int, float]:
        if self.vram is None and not self._vram_tried:
            self._vram_tried = True
            from .gpu import create_vram
            self.vram = create_vram()
        try:
            if self.vram is not None:
                return self.vram.sample()
            fn = getattr(self.oc, "process_vram_mb", None)
            return fn() if fn else {}
        except Exception:  # noqa: BLE001
            return {}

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
            self._note(tr("Батарея садится: игры в экономном режиме, разгон снят") if low
                       else tr("Питание от сети: обычный режим игр возвращён"))
        # после перегрева: разгон по памяти игры возвращается, когда остыло и прошло 2 минуты (или игра закрыта)
        if self.oc_error == "hot":
            try:
                t = self.oc.temperature() if hasattr(self.oc, "temperature") else None
            except Exception:  # noqa: BLE001
                t = None
            if not self.tracked or (t is not None and t < 75 and now - self._hot_at >= 120):
                self.oc_error = ""
        # сбой драйвера во время игры с разгоном
        if self.oc_applied > 0 and now - self._tdr_at >= 15:
            self._tdr_at = now
            try:
                if self.tdr_probe(20):
                    self._step_down(now, "driver")
            except Exception:  # noqa: BLE001
                pass
        # лёгкая или тяжёлая игра
        need = [(t, self.store.games.get(t.game_id)) for t in self.tracked.values() if t.game_id]
        need = [(t, g) for t, g in need if g is not None and not g.smart_off and not g.smart_class]
        if not need:
            return
        power = None
        vram: dict[int, float] = {}
        for t, g in need:
            known = smartmod.known_class(t.exe, t.name)
            if known:
                self._classify(g, "light" if known == "light" else "heavy")
                continue
            if power is None:
                try:
                    power = self.oc.power_ratio() if hasattr(self.oc, "power_ratio") else None
                except Exception:  # noqa: BLE001
                    power = None
                vram = self._vram_now()
            obs = self._obs.get(g.id)
            if obs is None:
                obs = self._obs[g.id] = smartmod.Observation(now)
            obs.add(now, power if len(self.tracked) == 1 else None, vram.get(t.pid))
            if obs.ready(now):
                verdict = obs.verdict()
                self._obs.pop(g.id, None)
                self._classify(g, verdict or "heavy")

    def _classify(self, g, verdict: str) -> None:
        g.smart_class = verdict
        if verdict == "light" and g.profile_by != "user" and g.profile != "light":
            g.profile, g.profile_by = "light", "smart"
            for t in self.tracked.values():
                if t.game_id == g.id:
                    t.profile = "light"
            self._note(tr("{name}: лёгкая игра — тихий режим, ноутбук не будет шуметь", name=g.name), g.id, "leave")
        self.store.save()

    def _cap_wanted(self) -> bool:
        s = self.store.settings
        if not s.smart or s.mode != "auto" or not self.tracked or self.oc_applied > 0 or self._cap_failed:
            return False
        if not getattr(self.oc, "available", False):
            return False
        for t in self.tracked.values():
            g = self.store.games.get(t.game_id) if t.game_id else None
            if g is None or g.smart_off or g.profile != "light" or smartmod.known_class(t.exe, t.name) == "competitive":
                return False
        return True

    def _set_cap(self, pct: int) -> bool:
        try:
            ok = bool(self.oc.set_clock_cap(pct))
        except Exception:  # noqa: BLE001
            ok = False
        return ok

    def _sync_clock_cap(self, now: float) -> None:
        """Лёгкие игры: ограничиваем частоту видеокарты, пока кадров с запасом больше частоты экрана."""
        if self.paused or self._resume_at is not None:
            return
        if not self._cap_wanted():
            if self.clock_cap or self.store.settings.clock_dirty:
                if self._set_cap(0) or not self.clock_cap:
                    self.clock_cap = 0
                    self._cap_target = smartmod.CAP_START
                    if self.store.settings.clock_dirty:
                        self.store.settings.clock_dirty = False
                        self.store.save()
            return
        if self.clock_cap and now - self._cap_at >= 10:
            self._cap_at = now
            fps = None
            if self.fps_source is not None:
                try:
                    fps = self.fps_source()
                except Exception:  # noqa: BLE001
                    fps = None
            self._cap_target = smartmod.next_cap(self._cap_target, fps, self.refresh_hz)
        target = self._cap_target
        if target == self.clock_cap:
            return
        if not self.store.settings.clock_dirty:
            self.store.settings.clock_dirty = True
            self.store.save()
        if self._set_cap(target if target < 100 else 0):
            if not self.clock_cap:
                self._log(tr("Лёгкая игра: частота видеокарты ограничена {pct}%, чтобы было тише", pct=target))
            self.clock_cap = target
            self._cap_at = now
        else:
            self._cap_failed = True               # драйвер не умеет: больше не пробуем в этом запуске
            self.store.settings.clock_dirty = False
            self.store.save()
            self._log(tr("Ограничение частоты видеокарты не поддерживается: для лёгких игр остаётся экономное питание"))

    def set_smart(self, on: bool) -> None:
        with self.lock:
            self.store.settings.smart = bool(on)
            self.store.save()
            if not on:
                self.bat_low = False
                self.fan_boost = False
                self._obs.clear()
            self._log(tr("Умный режим включён") if on else tr("Умный режим выключен: программа работает по-старому"))
            now = self.clock()
            self._update_power(now)
            self._sync_oc(now)
            self._sync_fan(now)
            self._sync_clock_cap(now)

    def leave_game_alone(self, game_id: str) -> str:
        """«Не трогай эту игру»: умный режим её больше не касается, его решения для неё отменяются."""
        with self.lock:
            g = self.store.games.get(game_id)
            if g is None:
                return ""
            g.smart_off = True
            if g.profile_by == "smart":
                g.profile, g.profile_by = "full", ""
                for t in self.tracked.values():
                    if t.game_id == g.id:
                        t.profile = "full"
            g.oc_ceiling = 4
            self.store.save()
            self._log(tr("{name}: умный режим больше не трогает эту игру", name=g.name))
            now = self.clock()
            self._update_power(now)
            self._sync_oc(now)
            self._sync_clock_cap(now)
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
            self.store.save()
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
            if (t is not None and self.store.settings.smart and self.oc_applied >= 2
                    and smartmod.STEP_DOWN_C <= t < gpuoc.TEMP_LIMIT_C):
                self._step_down(now, "hot", t)
            if t is not None and t >= gpuoc.TEMP_LIMIT_C:
                if self.store.settings.smart:
                    self._lower_ceiling(self._smart_games(), self.oc_applied - 1)
                self._oc_off(log_it=False)
                self.oc_level = 0
                self.store.settings.oc_level = 0
                self.store.save()
                self.oc_error = "hot"
                self._hot_at = now
                self._log(tr("Разгон GPU снят: видеокарта нагрелась до {t}°C (предел {lim}°C)", t=t, lim=gpuoc.TEMP_LIMIT_C))
                return
        want = self.want_oc()
        self.oc_actual = self._read_actual()         # что реально стоит в драйвере (None = драйвер не сообщает)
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
        if want == self.oc_applied and not self.oc_stuck:
            return
        if self._oc_fail_at is not None and now - self._oc_fail_at < RETRY_APPLY_SEC * 3:
            return
        pct = gpuoc.LEVEL_PERCENT[want]
        if not self.store.settings.oc_dirty:         # метка на диск ДО разгона: после падения будем знать, что снимать
            self.store.settings.oc_dirty = True
            self.store.save()
        code, off = self.oc.apply(pct)
        if code == gpuoc.OK:
            self.oc_applied, self.oc_offset, self.oc_error, self._oc_fail_at = want, off, "", None
            self.oc_stuck = False
            self._log(tr("Разгон GPU: {name} +{pct}% (+{mhz} МГц)", name=gpuoc.LEVEL_NAMES[want], pct=pct, mhz=off))
        else:
            self.oc_applied, self.oc_error, self._oc_fail_at = 0, code, now
            if code not in (gpuoc.NO_ADMIN, gpuoc.UNSUPPORTED, gpuoc.LOCKED):
                self.oc_stuck = True                 # непонятный сбой: частота могла измениться, снимаем с проверкой
            else:
                self.store.settings.oc_dirty = False
                self.store.save()
            self._log({gpuoc.NO_ADMIN: tr("Разгон GPU: нужны права администратора"),
                       gpuoc.UNSUPPORTED: tr("Разгон GPU не поддерживается этой видеокартой или драйвером"),
                       gpuoc.LOCKED: tr("Разгон GPU заблокирован производителем ноутбука или драйвером (допустимое смещение 0 МГц)")
                       }.get(code, tr("Разгон GPU не удалось включить")))

    # ------------------------------------------------------------ кулер
    def set_fan_level(self, level: int) -> None:
        with self.lock:
            self.fan_level = max(0, min(int(level), 3))
            self.store.settings.fan_level = self.fan_level
            self.store.save()
            self.fan_error = ""
            self.fan_note = ""
            self._fan_fail_at = None
            self._sync_fan(self.clock())

    def _overheat(self) -> tuple[str, float] | None:
        """Перегрев для ручных «Низкий»/«Средний»: (что, °C) или None."""
        try:
            if self._temps is not None:
                gpu, cpu = self._temps()
            else:
                gpu = self.oc.temperature() if hasattr(self.oc, "temperature") else None
                cpu = None
                if sys.platform.startswith("linux"):
                    from . import linux
                    cpu = linux.cpu_temp()
        except Exception:  # noqa: BLE001
            return None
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
            heavy = any(t.profile != "light" for t in self.tracked.values())
            try:
                gt = self.oc.temperature() if hasattr(self.oc, "temperature") else None
            except Exception:  # noqa: BLE001
                gt = None
            if self._temps is not None:
                try:
                    gt = self._temps()[0]
                except Exception:  # noqa: BLE001
                    pass
            if heavy and gt is not None and gt >= smartmod.FAN_BOOST_C and not self.fan_boost:
                self.fan_boost = True
                self._log(tr("Игра, видеокарта {t}°C: кулер на максимум, пока не остынет", t=round(gt)))
            elif self.fan_boost and (not heavy or gt is None or gt <= smartmod.FAN_CALM_C):
                self.fan_boost = False
                self._log(tr("Остыло: кулер снова в «Авто»"))
            if self.fan_boost:
                want = fanmod.MAX
        elif self.fan_boost:
            self.fan_boost = False
        if want in (fanmod.LOW, fanmod.MEDIUM):
            hot = self._overheat()
            if hot:
                what, t = hot
                self._log(tr("Кулер переключён в «Авто»: {what} нагрелся до {t}°C", what=what, t=round(t)))
                self.fan_level = want = fanmod.AUTO
                self.store.settings.fan_level = fanmod.AUTO
                self.store.save()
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
            self.store.save()
        code = self.fan.apply(want)
        if code == fanmod.OK:
            if want != self.fan_applied or self.fan_error:
                self._log(tr("Кулер: {name}", name=self.FAN_NAMES()[want]))
            self.fan_applied, self.fan_error, self._fan_fail_at = want, "", None
            self._fan_check_at = now
            if want == fanmod.AUTO and self.store.settings.fan_dirty:
                self.store.settings.fan_dirty = False
                self.store.save()
        else:
            if code != self.fan_error:
                self._log({fanmod.NO_ADMIN: tr("Кулер: нужны права администратора"),
                           fanmod.UNSUPPORTED: tr("Кулер: этот компьютер не даёт менять обороты")}.get(
                    code, tr("Кулер: не удалось переключить, повторю позже")))
            self.fan_error, self._fan_fail_at = code, now
            if code in (fanmod.NO_ADMIN, fanmod.UNSUPPORTED) and want != fanmod.AUTO and self.fan_applied == fanmod.AUTO:
                self.store.settings.fan_dirty = False   # ничего не поменялось
                self.store.save()

    @staticmethod
    def FAN_NAMES() -> dict:  # noqa: N802
        return {0: tr("Авто"), 1: tr("Низкий"), 2: tr("Средний"), 3: tr("Максимум")}

    def set_oc_level(self, level: int) -> None:
        with self.lock:
            self.oc_level = max(0, min(int(level), 4))
            self.store.settings.oc_level = min(self.oc_level, 3)
            if self.store.settings.smart:         # запоминаем уровень для запущенной игры; ручной выбор главнее
                for g in self._smart_games():
                    g.oc_level = min(self.oc_level, 3)
                    if self.oc_level > g.oc_ceiling:
                        g.oc_ceiling = self.oc_level
            self.store.save()
            self.oc_error = ""
            self._oc_fail_at = None
            self._sync_oc(self.clock())

    # ------------------------------------------------------------ снимок для UI
    def snapshot(self) -> dict:
        with self.lock:
            s = self.store.settings
            mode = self.applied or "quiet"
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
                       "level": (self.want_oc() if (s.smart and s.mode == "auto") else self.oc_level)},
                "smart": {"on": s.smart, "battery_low": self.bat_low, "clock_cap": self.clock_cap,
                          "fan_boost": self.fan_boost,
                          "game_ids": [t.game_id for t in self.tracked.values() if t.game_id],
                          "light_pid": next((t.pid for t in self.tracked.values() if t.profile == "light"), None)},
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
            procs = self._safe_list()
            tracked = {t.pid: t for t in self.tracked.values()}
            util = dict(self.last_util)
        groups: dict[str, dict] = {}
        for p in procs:
            if p.pid == me or p.name.lower() in ("playboosted.exe", "gameboost.exe"):
                continue
            if p.exe and os.path.normcase(p.exe).startswith(root):
                continue
            g = groups.setdefault((p.exe or p.name).lower(),
                                  {"name": p.name, "exe": p.exe, "gpu": 0.0, "pids": [], "tracked": "", "profile": ""})
            g["pids"].append(p.pid)
            g["gpu"] = max(g["gpu"], util.get(p.pid, 0.0))
            if p.pid in tracked:
                g["tracked"], g["profile"] = tracked[p.pid].label, tracked[p.pid].profile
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
            self.tick()

    def pop_unknown(self) -> list[dict]:
        with self.lock:
            out = list(self.unknown_events)
            self.unknown_events.clear()
            return out

    def run_loop(self, stop: threading.Event) -> None:
        self.start()
        while not stop.is_set():
            try:
                self.tick()
            except Exception:  # noqa: BLE001
                log.exception("tick failed")
            stop.wait(self.store.settings.poll_interval)
        # shutdown вызывает владелец


def pid_dead(pid: int, procs: dict) -> bool:
    return pid not in procs

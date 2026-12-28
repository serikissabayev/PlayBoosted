"""Антидребезг кнопок мыши.

Износившийся микропереключатель даёт «дребезг контактов»: один физический клик превращается
в два-три сигнала с интервалом единицы-десятки миллисекунд. Фильтр глушит нажатие, которое
пришло быстрее порога после предыдущего пропущенного события этой же кнопки.

Правила:
* первое нажатие всегда проходит сразу, без задержки;
* отпускание заглушённого нажатия тоже глушится, чтобы приложение не увидело «лишний» up
  и кнопка не залипла (события устройства всегда чередуются down/up);
* синтетические события (макросы, удалённый рабочий стол) не трогаем.
"""
from __future__ import annotations

import logging
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass

from .i18n import N_, tr

log = logging.getLogger("gameboost.mouse")


def button_name(btn: str) -> str:
    return {"left": tr("Левая"), "right": tr("Правая"), "middle": tr("Средняя")}.get(btn, btn)

MASK = 0xFFFFFFFF  # время в хуке 32-битное и переполняется примерно раз в 49 суток


class Debouncer:
    """Чистая логика без привязки к ОС (удобно тестировать)."""

    def __init__(self):
        self._st: dict[str, dict] = {}

    def reset(self):
        self._st.clear()

    def feed(self, btn: str, down: bool, t: int, thr: int, apply: bool = True):
        """Возвращает (заблокировать?, интервал от прошлого нажатия этой кнопки или None)."""
        s = self._st.setdefault(btn, {"last": None, "anyd": None, "supp": False})
        if down:
            interval = None if s["anyd"] is None else (t - s["anyd"]) & MASK
            s["anyd"] = t
            block = False
            if apply and thr > 0 and s["last"] is not None and ((t - s["last"]) & MASK) < thr:
                block = True
            if block:
                s["supp"] = True
            else:
                s["supp"] = False
                s["last"] = t
            return block, interval
        if s["supp"]:           # парное отпускание к заглушённому нажатию
            s["supp"] = False
            return True, None
        s["last"] = t
        return False, None


@dataclass
class MouseEvent:
    seq: int
    ts: float
    btn: str
    interval: int | None
    blocked: bool


class MouseFilter:
    def __init__(self, settings, backend=None):
        self.s = settings
        self.backend = backend if backend is not None else create_backend()
        self.deb = Debouncer()
        self.events: deque[MouseEvent] = deque(maxlen=80)
        self.seq = 0
        self.monitor = False          # режим проверки: показываем интервалы, даже если фильтр выключен
        self.paused = False           # пауза на время игры
        self.min_interval: int | None = None
        self.dirty = False
        self._saved_at = 0.0
        self.running = False
        self._skey = N_("выключен")
        self._skw: dict = {}
        self._lock = threading.Lock()

    @property
    def status(self) -> str:
        return tr(self._skey, **self._skw)

    # ------------------------------------------------------------ обработка события
    def threshold(self, btn: str) -> int:
        return int(getattr(self.s, f"mouse_{btn}_ms", 0) or 0)

    @property
    def active(self) -> bool:
        return bool(self.s.mouse_enabled) and not self.paused

    def on_event(self, btn: str, down: bool, t: int, injected: bool = False) -> bool:
        """True = событие надо проглотить."""
        if injected:
            return False
        with self._lock:
            block, interval = self.deb.feed(btn, down, t, self.threshold(btn), self.active)
            if down and (block or self.monitor):
                self.seq += 1
                self.events.append(MouseEvent(self.seq, time.time(), btn, interval, block))
                if interval is not None and interval < 1000:
                    if self.min_interval is None or interval < self.min_interval:
                        self.min_interval = interval
            if down and block:
                day = time.strftime("%Y-%m-%d")
                if self.s.mouse_day != day:
                    self.s.mouse_day = day
                    self.s.mouse_blocked_today = 0
                self.s.mouse_blocked_today += 1
                self.s.mouse_blocked_total += 1
                self.dirty = True
        return block

    # ------------------------------------------------------------ жизненный цикл
    def sync(self) -> None:
        """Ставит или снимает системный хук в зависимости от настроек."""
        want = self.active or self.monitor        # на время игры хук снимается совсем: античиты чужих хуков не любят
        if want and not self.running:
            ok, msg = self.backend.start(self.on_event)
            self.running = ok
            self._skey, self._skw = (N_("работает"), {}) if ok else (N_("не удалось включить: {msg}"), {"msg": msg})
            if not ok:
                log.warning("mouse hook: %s", msg)
            else:
                self.deb.reset()
        elif not want and self.running:
            self.backend.stop()
            self.running = False
        if not want:
            self._skey, self._skw = (N_("пауза: идёт игра") if self.s.mouse_enabled else N_("выключен")), {}
        elif want and self.running:
            self._skey = N_("работает")
            self._skw = {}

    def stop(self) -> None:
        if self.running:
            self.backend.stop()
            self.running = False

    def clear_events(self) -> None:
        with self._lock:
            self.events.clear()
            self.min_interval = None

    def blocked_today(self) -> int:
        return self.s.mouse_blocked_today if self.s.mouse_day == time.strftime("%Y-%m-%d") else 0


# ====================================================================== бэкенды
class NullBackend:
    def start(self, cb):
        return False, tr("антидребезг работает только в Windows")

    def stop(self):
        pass


class FakeBackend:
    """Для тестов: ничего не ставит, события подаются вручную."""

    def __init__(self, ok=True):
        self.ok, self.cb, self.started, self.stopped = ok, None, 0, 0

    def start(self, cb):
        self.cb = cb
        self.started += 1
        return (True, "") if self.ok else (False, "тест")

    def stop(self):
        self.stopped += 1


def make_structs():
    """Структуры Windows с явными размерами полей (одинаковы на любой платформе, что позволяет их тестировать)."""
    import ctypes

    class POINT(ctypes.Structure):
        _fields_ = [("x", ctypes.c_int32), ("y", ctypes.c_int32)]

    class MSLLHOOKSTRUCT(ctypes.Structure):
        _fields_ = [("pt", POINT), ("mouseData", ctypes.c_uint32), ("flags", ctypes.c_uint32),
                    ("time", ctypes.c_uint32), ("dwExtraInfo", ctypes.c_size_t)]

    class MSG(ctypes.Structure):
        _fields_ = [("hwnd", ctypes.c_void_p), ("message", ctypes.c_uint32), ("wParam", ctypes.c_size_t),
                    ("lParam", ctypes.c_ssize_t), ("time", ctypes.c_uint32), ("pt", POINT)]

    return POINT, MSLLHOOKSTRUCT, MSG


class WinHookBackend:
    """Низкоуровневый хук мыши (WH_MOUSE_LL) в отдельном потоке с циклом сообщений."""

    WH_MOUSE_LL = 14
    WM_QUIT = 0x0012
    MAP = {0x0201: ("left", True), 0x0202: ("left", False),
           0x0204: ("right", True), 0x0205: ("right", False),
           0x0207: ("middle", True), 0x0208: ("middle", False)}

    def __init__(self):
        self._thread: threading.Thread | None = None
        self._tid = 0
        self._ready = threading.Event()
        self._ok = False
        self._err = ""
        self._cb = None

    def start(self, cb):
        if self._thread and self._thread.is_alive():
            return True, ""
        self._cb = cb
        self._ready.clear()
        self._ok, self._err = False, ""
        self._thread = threading.Thread(target=self._run, daemon=True, name="mouse-hook")
        self._thread.start()
        self._ready.wait(3)
        return self._ok, self._err

    def stop(self):
        if self._thread and self._thread.is_alive() and self._tid:
            import ctypes
            try:
                ctypes.WinDLL("user32").PostThreadMessageW(self._tid, self.WM_QUIT, 0, 0)
            except (AttributeError, OSError):      # поток уже сам завершился или не Windows
                pass
            self._thread.join(timeout=2)
        self._thread = None

    def _run(self):
        import ctypes
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

        POINT, MSLLHOOKSTRUCT, MSG = make_structs()

        HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, ctypes.c_size_t, ctypes.c_ssize_t)
        user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, ctypes.c_void_p, ctypes.c_uint32]
        user32.SetWindowsHookExW.restype = ctypes.c_void_p
        user32.CallNextHookEx.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_size_t, ctypes.c_ssize_t]
        user32.CallNextHookEx.restype = ctypes.c_ssize_t
        user32.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
        user32.GetMessageW.argtypes = [ctypes.POINTER(MSG), ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint]
        user32.GetMessageW.restype = ctypes.c_int
        kernel32.GetModuleHandleW.argtypes = [ctypes.c_wchar_p]
        kernel32.GetModuleHandleW.restype = ctypes.c_void_p
        kernel32.GetCurrentThreadId.restype = ctypes.c_uint32

        cb = self._cb
        MAP = self.MAP

        def proc(n_code, w_param, l_param):
            try:
                if n_code == 0:
                    m = MAP.get(w_param)
                    if m:
                        info = ctypes.cast(ctypes.c_void_p(l_param), ctypes.POINTER(MSLLHOOKSTRUCT)).contents
                        if cb(m[0], m[1], info.time, bool(info.flags & 0x01)):
                            return 1
            except Exception:  # noqa: BLE001  - хук не должен падать никогда
                pass
            return user32.CallNextHookEx(None, n_code, w_param, l_param)

        self._proc = HOOKPROC(proc)  # держим ссылку, иначе сборщик мусора убьёт колбэк
        self._tid = kernel32.GetCurrentThreadId()
        hook = user32.SetWindowsHookExW(self.WH_MOUSE_LL, self._proc, kernel32.GetModuleHandleW(None), 0)
        if not hook:
            self._err = tr("SetWindowsHookEx, код ошибки {code}", code=ctypes.get_last_error())
            self._ready.set()
            return
        self._ok = True
        self._ready.set()
        msg = MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            pass
        user32.UnhookWindowsHookEx(hook)


def create_backend():
    return WinHookBackend() if sys.platform == "win32" else NullBackend()

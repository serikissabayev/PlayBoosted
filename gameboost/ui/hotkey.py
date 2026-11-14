"""Глобальные горячие клавиши (Windows: RegisterHotKey, Linux: XGrabKey) в отдельном потоке. Сигналы приходят в поток интерфейса."""
from __future__ import annotations

import logging
import sys
import threading

from PySide6.QtCore import QObject, Signal

log = logging.getLogger("gameboost.hotkey")

MOD_CONTROL, MOD_SHIFT, MOD_NOREPEAT = 0x0002, 0x0004, 0x4000
VK_0 = 0x30
WM_HOTKEY, WM_QUIT = 0x0312, 0x0012
TEXT = "Ctrl+Shift+0"
TEXT_OC_UP, TEXT_OC_DOWN = "Ctrl+Shift+PgUp", "Ctrl+Shift+PgDown"

# имя -> (код клавиши Windows, keysym X11). Модификаторы у всех одни: Ctrl+Shift
KEYS = {
    "overlay": (0x30, 0x30),          # 0
    "oc_up": (0x21, 0xFF55),          # Page Up
    "oc_down": (0x22, 0xFF56),        # Page Down
}
REPEAT_GUARD_S = 0.25                 # X11 шлёт автоповтор при удержании: одно нажатие = один шаг


class GlobalHotkey(QObject):
    pressed = Signal()                # Ctrl+Shift+0 (оверлей), оставлено для совместимости
    triggered = Signal(str)           # имя из KEYS

    def __init__(self, mods: int = MOD_CONTROL | MOD_SHIFT, vk: int = VK_0):
        super().__init__()
        self.mods, self.vk = mods, vk
        self._tid = 0
        self._thread: threading.Thread | None = None
        self.ok = False
        self.failed: list[str] = []   # какие сочетания не удалось занять
        self._stop_flag = False
        self._last: dict[str, float] = {}

    def _fire(self, name: str, now: float | None = None) -> bool:
        """Сообщить о нажатии, отсекая автоповтор. Возвращает, было ли событие отправлено."""
        import time
        now = time.monotonic() if now is None else now
        if now - self._last.get(name, -1e9) < REPEAT_GUARD_S:
            self._last[name] = now    # удержание продлевает паузу
            return False
        self._last[name] = now
        self.triggered.emit(name)
        if name == "overlay":
            self.pressed.emit()
        return True

    def start(self) -> None:
        if self._thread:
            return
        if sys.platform.startswith("linux"):
            target = self._run_x11
        elif sys.platform == "win32":
            target = self._run
        else:
            return
        self._thread = threading.Thread(target=target, daemon=True, name="hotkey")
        self._thread.start()

    def _run_x11(self) -> None:
        """X11 (в том числе XWayland, где обычно и запускаются игры): XGrabKey на корневом окне."""
        import ctypes
        import ctypes.util
        import time
        try:
            x = ctypes.CDLL(ctypes.util.find_library("X11") or "libX11.so.6")
        except OSError:
            return
        x.XOpenDisplay.restype = ctypes.c_void_p
        x.XOpenDisplay.argtypes = [ctypes.c_char_p]
        x.XDefaultRootWindow.restype = ctypes.c_ulong
        x.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
        x.XKeysymToKeycode.restype = ctypes.c_ubyte
        x.XKeysymToKeycode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        x.XGrabKey.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_uint, ctypes.c_ulong, ctypes.c_int,
                               ctypes.c_int, ctypes.c_int]
        x.XSelectInput.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_long]
        x.XPending.argtypes = [ctypes.c_void_p]
        x.XNextEvent.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        x.XSync.argtypes = [ctypes.c_void_p, ctypes.c_int]
        failed = []
        handler_t = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)
        handler = handler_t(lambda *_: failed.append(1) or 0)    # BadAccess, если сочетание уже занято
        x.XSetErrorHandler(handler)
        d = x.XOpenDisplay(None)
        if not d:
            return
        root = x.XDefaultRootWindow(d)
        mods = 0x4 | 0x1                               # Control | Shift
        codes: dict[int, str] = {}
        for name, (_vk, keysym) in KEYS.items():
            code = x.XKeysymToKeycode(d, keysym)
            if not code:
                self.failed.append(name)
                continue
            failed.clear()
            for extra in (0, 0x2, 0x10, 0x12):         # с учётом CapsLock / NumLock
                x.XGrabKey(d, code, mods | extra, root, 1, 1, 1)
            x.XSync(d, 0)
            if failed:
                self.failed.append(name)
                log.warning("XGrabKey %s не удалось (занято?)", name)
            else:
                codes[int(code)] = name
        x.XSelectInput(d, root, 1)                     # KeyPressMask
        x.XSync(d, 0)
        if not codes:
            return
        self.ok = "overlay" in codes.values()
        self._stop_flag = False

        class XKeyEvent(ctypes.Structure):
            _fields_ = [("type", ctypes.c_int), ("serial", ctypes.c_ulong), ("send_event", ctypes.c_int),
                        ("display", ctypes.c_void_p), ("window", ctypes.c_ulong), ("root", ctypes.c_ulong),
                        ("subwindow", ctypes.c_ulong), ("time", ctypes.c_ulong), ("x", ctypes.c_int),
                        ("y", ctypes.c_int), ("x_root", ctypes.c_int), ("y_root", ctypes.c_int),
                        ("state", ctypes.c_uint), ("keycode", ctypes.c_uint), ("same_screen", ctypes.c_int)]
        buf = ctypes.create_string_buffer(192)
        while not self._stop_flag:
            while x.XPending(d):
                x.XNextEvent(d, buf)
                ev = XKeyEvent.from_buffer(buf)
                # KeyPress строго с Ctrl+Shift и без Alt/Super: корневое окно получает и обычные нажатия
                if ev.type == 2 and ev.keycode in codes and (ev.state & 0x4D) == 0x5:
                    self._fire(codes[ev.keycode])
            time.sleep(0.05)

    def stop(self) -> None:
        self._stop_flag = True
        if self._tid:
            try:
                import ctypes
                ctypes.windll.user32.PostThreadMessageW(self._tid, WM_QUIT, 0, 0)
            except Exception:  # noqa: BLE001
                pass

    def _run(self) -> None:
        import ctypes
        from ctypes import wintypes
        user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
        self._tid = kernel32.GetCurrentThreadId()
        ids: dict[int, str] = {}
        for i, (name, (vk, _sym)) in enumerate(KEYS.items(), start=1):
            if user32.RegisterHotKey(None, i, self.mods | MOD_NOREPEAT, vk):
                ids[i] = name
            else:
                self.failed.append(name)
                log.warning("RegisterHotKey %s не удалось (занята другой программой?)", name)
        if not ids:
            return
        self.ok = "overlay" in ids.values()
        msg = wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == WM_HOTKEY and msg.wParam in ids:
                    self._fire(ids[msg.wParam])
        finally:
            for i in ids:
                user32.UnregisterHotKey(None, i)

"""Глобальная горячая клавиша Windows (RegisterHotKey) в отдельном потоке. Сигнал приходит в поток интерфейса."""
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


class GlobalHotkey(QObject):
    pressed = Signal()

    def __init__(self, mods: int = MOD_CONTROL | MOD_SHIFT, vk: int = VK_0):
        super().__init__()
        self.mods, self.vk = mods, vk
        self._tid = 0
        self._thread: threading.Thread | None = None
        self.ok = False
        self._stop_flag = False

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
        code = x.XKeysymToKeycode(d, 0x30)             # XK_0
        mods = 0x4 | 0x1                               # Control | Shift
        for extra in (0, 0x2, 0x10, 0x12):             # с учётом CapsLock / NumLock
            x.XGrabKey(d, code, mods | extra, root, 1, 1, 1)
        x.XSelectInput(d, root, 1)                     # KeyPressMask
        x.XSync(d, 0)
        if failed:
            log.warning("XGrabKey %s не удалось (занято?)", TEXT)
            return
        self.ok = True
        self._stop_flag = False
        buf = ctypes.create_string_buffer(192)
        while not self._stop_flag:
            while x.XPending(d):
                x.XNextEvent(d, buf)
                if int.from_bytes(buf.raw[:4], "little") == 2:     # KeyPress
                    self.pressed.emit()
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
        if not user32.RegisterHotKey(None, 1, self.mods | MOD_NOREPEAT, self.vk):
            log.warning("RegisterHotKey %s не удалось (занята другой программой?)", TEXT)
            return
        self.ok = True
        msg = wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == WM_HOTKEY:
                    self.pressed.emit()
        finally:
            user32.UnregisterHotKey(None, 1)

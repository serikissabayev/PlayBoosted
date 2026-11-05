"""Глобальная горячая клавиша Windows (RegisterHotKey) в отдельном потоке. Сигнал приходит в поток интерфейса."""
from __future__ import annotations

import logging
import sys
import threading

from PyQt6.QtCore import QObject, pyqtSignal

log = logging.getLogger("gameboost.hotkey")

MOD_CONTROL, MOD_SHIFT, MOD_NOREPEAT = 0x0002, 0x0004, 0x4000
VK_0 = 0x30
WM_HOTKEY, WM_QUIT = 0x0312, 0x0012
TEXT = "Ctrl+Shift+0"


class GlobalHotkey(QObject):
    pressed = pyqtSignal()

    def __init__(self, mods: int = MOD_CONTROL | MOD_SHIFT, vk: int = VK_0):
        super().__init__()
        self.mods, self.vk = mods, vk
        self._tid = 0
        self._thread: threading.Thread | None = None
        self.ok = False

    def start(self) -> None:
        if sys.platform != "win32" or self._thread:
            return
        self._thread = threading.Thread(target=self._run, daemon=True, name="hotkey")
        self._thread.start()

    def stop(self) -> None:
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

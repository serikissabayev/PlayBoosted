"""Окна «поверх всех» над играми (оверлей, уведомление о разгоне) и распознавание полноэкранного режима игры.

Qt ставит признак «поверх всех» один раз при показе. Игры в окне или в окне без рамки часто сами объявляют
себя «поверх всех» и перекрывают нас. Поэтому окно оверлея регулярно заново поднимается наверх — без фокуса,
без кликов, игра ничего не замечает. В настоящем полноэкранном режиме (exclusive fullscreen) Windows не рисует
поверх игры никакие обычные окна; это распознаётся, чтобы подсказать человеку режим «Окно без рамки».
"""
from __future__ import annotations

import sys

GWL_EXSTYLE = -20
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_TOPMOST = 0x00000008
WS_EX_NOACTIVATE = 0x08000000
HWND_TOPMOST = -1
SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE, SWP_NOOWNERZORDER = 0x0001, 0x0002, 0x0010, 0x0200
QUNS_RUNNING_D3D_FULL_SCREEN = 3


def _user32():
    import ctypes
    u = ctypes.windll.user32
    u.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    u.GetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int]
    u.SetWindowLongPtrW.restype = ctypes.c_ssize_t
    u.SetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t]
    u.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                               ctypes.c_int, ctypes.c_uint]
    return u


def prepare(widget) -> bool:
    """Оверлейные свойства окна: не берёт фокус, пропускает клики, нет кнопки на панели задач, поверх всех."""
    if sys.platform != "win32":
        return False
    try:
        u = _user32()
        hwnd = int(widget.winId())
        ex = u.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
        u.SetWindowLongPtrW(hwnd, GWL_EXSTYLE,
                            ex | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_TOPMOST)
        return raise_top(widget)
    except Exception:  # noqa: BLE001
        return False


def raise_top(widget) -> bool:
    """Поднять окно над всеми, в том числе над игрой, объявившей себя «поверх всех». Фокус не забирается."""
    if sys.platform != "win32" or not widget.isVisible():
        return False
    try:
        return bool(_user32().SetWindowPos(int(widget.winId()), HWND_TOPMOST, 0, 0, 0, 0,
                                           SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_NOOWNERZORDER))
    except Exception:  # noqa: BLE001
        return False


def exclusive_fullscreen() -> bool:
    """Сейчас на экране игра в настоящем полноэкранном режиме (Direct3D exclusive)?"""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        state = ctypes.c_int(0)
        if ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state)) != 0:
            return False
        return state.value == QUNS_RUNNING_D3D_FULL_SCREEN
    except Exception:  # noqa: BLE001
        return False


def minimize_foreground() -> bool:
    """Свернуть окно, которое сейчас на переднем плане (игру)."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        u = ctypes.windll.user32
        u.GetForegroundWindow.restype = ctypes.c_void_p
        u.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
        hwnd = u.GetForegroundWindow()
        if not hwnd:
            return False
        u.ShowWindow(hwnd, 6)                          # SW_MINIMIZE
        return True
    except Exception:  # noqa: BLE001
        return False

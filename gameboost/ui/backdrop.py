"""Полупрозрачный стиль Windows 11: Mica / Acrylic через DWM. На других системах и старых Windows тихо отключается."""
from __future__ import annotations

import ctypes
import sys

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QWidget

DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWA_SYSTEMBACKDROP_TYPE = 38
KINDS = {"off": 1, "aurora": 1, "mica": 2, "acrylic": 3, "tabbed": 4}
DWMWA_CAPTION_COLOR = 35
DWMWA_TEXT_COLOR = 36


def supported() -> bool:
    """Нужна Windows 11 22H2 (сборка 22621+): там появился DWMWA_SYSTEMBACKDROP_TYPE."""
    if sys.platform != "win32":
        return False
    try:
        return sys.getwindowsversion().build >= 22621  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        return False


def _set(hwnd: int, attr: int, value: int) -> bool:
    try:
        v = ctypes.c_int(value)
        rc = ctypes.windll.dwmapi.DwmSetWindowAttribute(ctypes.c_void_p(hwnd), attr, ctypes.byref(v), 4)  # type: ignore[attr-defined]
        return rc == 0
    except Exception:  # noqa: BLE001
        return False


class _MARGINS(ctypes.Structure):
    _fields_ = [("l", ctypes.c_int), ("r", ctypes.c_int), ("t", ctypes.c_int), ("b", ctypes.c_int)]


def _extend_frame(hwnd: int, on: bool = True) -> bool:
    """Без этого прозрачная область окна остаётся чёрной: Mica/Acrylic рисуются только под «стеклом» рамки."""
    try:
        m = _MARGINS(-1, -1, -1, -1) if on else _MARGINS(0, 0, 0, 0)
        return ctypes.windll.dwmapi.DwmExtendFrameIntoClientArea(ctypes.c_void_p(hwnd), ctypes.byref(m)) == 0  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        return False


def apply(widget: QWidget, dark: bool, kind: str) -> bool:
    """Включает материал окна. kind: mica | acrylic | tabbed | off. Возвращает True, если применилось."""
    if not supported():
        return False
    hwnd = int(widget.winId())
    ok = _extend_frame(hwnd, kind != "off")
    ok &= _set(hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE, 1 if dark else 0)
    ok &= _set(hwnd, DWMWA_SYSTEMBACKDROP_TYPE, KINDS.get(kind, 1))
    return ok


def glass_active(kind: str) -> bool:
    """Панели полупрозрачные: встроенный градиент работает везде, Mica/Acrylic только на Windows 11 22H2+."""
    if kind == "aurora":
        return True
    return kind != "off" and supported()


def real_backdrop(kind: str) -> bool:
    return kind in ("mica", "acrylic") and supported()


def tint_caption(widget: QWidget, rgb: tuple[int, int, int], dark: bool) -> bool:
    """Красит заголовок окна под цвет фона (Windows 11)."""
    if not supported():
        return False
    hwnd = int(widget.winId())
    colorref = rgb[0] | (rgb[1] << 8) | (rgb[2] << 16)
    txt = 0xFFFFFF if dark else 0x1A1A1A
    return _set(hwnd, DWMWA_CAPTION_COLOR, colorref) & _set(hwnd, DWMWA_TEXT_COLOR, txt)


class PopupGlass(QObject):
    """Выпадающие списки и меню получают тот же материал: прозрачный фон плюс акрил/округлые углы Windows 11."""

    def __init__(self, parent, get_dark, get_kind):
        super().__init__(parent)
        self._dark, self._kind = get_dark, get_kind

    @staticmethod
    def _is_popup(obj) -> bool:
        if not isinstance(obj, QWidget) or not obj.isWindow():
            return False
        name = obj.metaObject().className()
        return name == "QComboBoxPrivateContainer" or obj.inherits("QMenu")

    def eventFilter(self, obj, ev):  # noqa: N802
        if not real_backdrop(self._kind()):
            return False
        t = ev.type()
        if t == QEvent.Type.Polish and self._is_popup(obj):
            obj.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
            obj.setWindowFlag(Qt.WindowType.NoDropShadowWindowHint, True)
        elif t == QEvent.Type.Show and self._is_popup(obj):
            hwnd = int(obj.winId())
            _extend_frame(hwnd)
            _set(hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE, 1 if self._dark() else 0)
            _set(hwnd, DWMWA_WINDOW_CORNER_PREFERENCE, 2)          # скруглённые углы
            _set(hwnd, DWMWA_SYSTEMBACKDROP_TYPE, KINDS["acrylic"])
        return False

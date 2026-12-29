"""Чистое окружение: программа может работать с правами администратора, а переменные окружения человек (и любая его
программа, в том числе вирус) меняет без всяких прав. Часть из них указывает, откуда грузить библиотеки и запускать
файлы, поэтому собранная программа убирает их до загрузки Qt, а системные программы Windows зовёт по полному пути.

Подключается самым первым: здесь только стандартная библиотека.
"""
from __future__ import annotations

import os
import sys

# переменные Qt, которые ничего не загружают: масштаб, тема, способ ввода
QT_HARMLESS = {"QT_SCALE_FACTOR", "QT_SCREEN_SCALE_FACTORS", "QT_AUTO_SCREEN_SCALE_FACTOR", "QT_ENABLE_HIGHDPI_SCALING",
               "QT_SCALE_FACTOR_ROUNDING_POLICY", "QT_FONT_DPI", "QT_USE_PHYSICAL_DPI", "QT_QPA_PLATFORM",
               "QT_QPA_PLATFORMTHEME", "QT_IM_MODULE", "QT_IM_MODULES", "QT_ACCESSIBILITY",
               "QT_LINUX_ACCESSIBILITY_ALWAYS_ON", "QT_STYLE_OVERRIDE"}
BAD_PREFIXES = ("QT_", "QML", "QSG_", "OPENSSL_", "SSL_", "COR_", "CORECLR_", "COMPLUS_", "DOTNET_", "PYTHON")
BAD_NAMES = {"PSMODULEPATH", "__COMPAT_LAYER"}


def is_bad(name: str, value: str, own_dir: str = "") -> bool:
    n = name.upper()
    if n in QT_HARMLESS:
        return False
    if not (n in BAD_NAMES or n.startswith(BAD_PREFIXES)):
        return False
    if own_dir and n in ("QT_PLUGIN_PATH", "QML2_IMPORT_PATH"):      # их ставит сама сборка: на свою же папку
        own = os.path.normcase(os.path.abspath(own_dir)) + os.sep
        if value and all(os.path.normcase(os.path.abspath(p)).startswith(own) for p in value.split(os.pathsep) if p):
            return False
    return True


def _win_dir(fn: str) -> str:
    import ctypes
    buf = ctypes.create_unicode_buffer(300)
    n = getattr(ctypes.windll.kernel32, fn)(buf, 300)
    if not 0 < n < 300:
        raise OSError(fn)
    return buf.value


def system_dir() -> str:
    """Настоящая C:\\Windows\\System32: спрашиваем Windows, а не переменную SystemRoot."""
    return _win_dir("GetSystemDirectoryW")


def windows_dir() -> str:
    return _win_dir("GetSystemWindowsDirectoryW")


def program_files() -> list[str]:
    """Настоящие Program Files и Program Files (x86)."""
    import ctypes
    out = []
    for csidl in (0x26, 0x2A):
        buf = ctypes.create_unicode_buffer(260)
        if ctypes.windll.shell32.SHGetFolderPathW(None, csidl, None, 0, buf) == 0 and buf.value:
            out.append(buf.value)
    return out


SUBDIRS = {"powershell": ("WindowsPowerShell", "v1.0")}


def sysexe(name: str) -> str:
    """Полный путь системной программы Windows. На других системах имя возвращается как есть."""
    if sys.platform != "win32" or os.path.dirname(name):
        return name
    base = name[:-4] if name.lower().endswith(".exe") else name
    try:
        root = system_dir()
    except AttributeError:                   # не настоящая Windows (тесты)
        return name
    return os.path.join(root, *SUBDIRS.get(base.lower(), ()), base + ".exe")


def clean(env=None, frozen=None, platform=None, own_dir=None) -> list[str]:
    """Убирает опасные переменные из окружения собранной программы. Возвращает имена убранных (для журнала)."""
    env = os.environ if env is None else env
    frozen = getattr(sys, "frozen", False) if frozen is None else frozen
    platform = sys.platform if platform is None else platform
    own_dir = getattr(sys, "_MEIPASS", "") if own_dir is None else own_dir
    if not frozen:
        return []
    gone = [k for k in list(env) if is_bad(k, env.get(k, ""), own_dir)]
    if platform == "win32" and "QT_QPA_PLATFORM" in env:
        gone.append("QT_QPA_PLATFORM")
    for k in gone:
        env.pop(k, None)
    if platform == "win32":
        try:
            sysdir, win = system_dir(), windows_dir()
            env["SystemRoot"] = env["windir"] = win
            env["ComSpec"] = os.path.join(sysdir, "cmd.exe")
            env["PATH"] = os.pathsep.join(p for p in (
                own_dir, sysdir, win, os.path.join(sysdir, "Wbem"),
                os.path.join(sysdir, "WindowsPowerShell", "v1.0")) if p)
        except (OSError, AttributeError):
            pass
    return sorted(gone)

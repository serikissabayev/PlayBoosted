"""Два языка интерфейса: русский и английский.

Исходные строки в коде русские. tr("русский текст") возвращает его же, а при выбранном английском берёт
перевод из словаря EN (gameboost/i18n_en.py). Плейсхолдеры: tr("Найдено: {n}", n=5).
N_("текст") лишь помечает строку для словаря (когда перевод нужен позже, например, статус GPU).
"""
from __future__ import annotations

from .i18n_en import EN

_LANG = "ru"
LANGUAGES = ("ru", "en")


def system_language() -> str:
    """Язык системы: русский (и близкие: украинский, белорусский, казахский) -> ru, иначе en."""
    try:
        from PySide6.QtCore import QLocale
        name = QLocale.system().name().lower()
    except Exception:  # noqa: BLE001
        import locale
        name = (locale.getlocale()[0] or "").lower()
    return "ru" if name[:2] in ("ru", "uk", "be", "kk") else "en"


def resolve(code: str) -> str:
    return code if code in LANGUAGES else system_language()


def set_language(code: str) -> str:
    """code: auto | ru | en. Возвращает фактически выбранный язык."""
    global _LANG
    _LANG = resolve(code)
    return _LANG


def current() -> str:
    return _LANG


class Msg(str):
    """Результат tr(): обычная строка, но помнит исходный ключ и параметры, чтобы перевести её заново при смене языка."""
    key: str = ""
    kw: dict = {}


def tr(text: str, **kw) -> str:
    s = EN.get(text, text) if _LANG == "en" else text
    m = Msg(s.format(**kw) if kw else s)
    m.key, m.kw = text, kw
    return m


def retr(m) -> str:
    """Перевести сохранённое сообщение на текущий язык (обычные строки возвращаются как есть)."""
    if not isinstance(m, Msg):
        return str(m)
    return tr(m.key, **{k: (retr(v) if isinstance(v, Msg) else v) for k, v in m.kw.items()})


def N_(text: str) -> str:
    """Пометка строки для перевода без немедленной подстановки."""
    return text

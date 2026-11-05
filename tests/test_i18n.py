import ast
import glob
import os
import string

from gameboost import i18n
from gameboost.i18n_en import EN

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _keys():
    keys = set()
    files = glob.glob(os.path.join(ROOT, "gameboost", "**", "*.py"), recursive=True) + [os.path.join(ROOT, "main.py")]
    for f in files:
        for n in ast.walk(ast.parse(open(f, encoding="utf-8").read())):
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in ("tr", "N_") and n.args \
                    and isinstance(n.args[0], ast.Constant) and isinstance(n.args[0].value, str):
                keys.add(n.args[0].value)
    return keys


def _ph(s):
    return sorted(x[1] for x in string.Formatter().parse(s) if x[1])


def test_every_key_translated():
    missing = [k for k in _keys() if k not in EN]
    assert not missing, missing


def test_no_stale_keys():
    assert not [k for k in EN if k not in _keys()]


def test_placeholders_match():
    for k, v in EN.items():
        assert _ph(k) == _ph(v), (k, v)


def test_switch():
    try:
        i18n.set_language("en")
        assert i18n.tr("Выход") == "Exit"
        assert i18n.tr("Добавлено: {name}", name="X") == "Added: X"
        i18n.set_language("ru")
        assert i18n.tr("Выход") == "Выход"
        assert i18n.resolve("ru") == "ru" and i18n.resolve("en") == "en"
    finally:
        i18n.set_language("ru")


def test_log_is_retranslated_on_language_switch(tmp_path):
    from gameboost.i18n import tr, retr
    try:
        i18n.set_language("ru")
        m = tr("Игра закрыта: {label} (PID {pid})", label="X", pid=1)
        assert str(m).startswith("Игра закрыта")
        i18n.set_language("en")
        assert retr(m) == "Game closed: X (PID 1)"
        assert retr("plain") == "plain"
    finally:
        i18n.set_language("ru")


def test_bat_files_use_crlf():
    """cmd.exe ломает разбор .bat с переводами строк LF (мусорные команды вместо текста)."""
    for f in glob.glob(os.path.join(ROOT, "*.bat")):
        data = open(f, "rb").read()
        assert b"\r\n" in data and b"\n" not in data.replace(b"\r\n", b""), f

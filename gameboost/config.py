"""Настройки, список игр, исключения. Всё хранится в JSON в %APPDATA%\\PlayBoosted."""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

APP_NAME = "PlayBoosted"
APP_VERSION = "1.2.0"

DEFAULT_EXCLUSIONS = [
    # браузеры и веб-оболочки
    "chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "vivaldi.exe",
    "msedgewebview2.exe", "steamwebhelper.exe", "cefsharp.browsersubprocess.exe",
    # система
    "dwm.exe", "explorer.exe", "applicationframehost.exe", "searchhost.exe", "searchapp.exe",
    "shellexperiencehost.exe", "startmenuexperiencehost.exe", "textinputhost.exe",
    "systemsettings.exe", "taskmgr.exe", "widgets.exe", "lockapp.exe",
    # офис и общение
    "winword.exe", "excel.exe", "powerpnt.exe", "outlook.exe", "onenote.exe",
    "teams.exe", "ms-teams.exe", "telegram.exe", "whatsapp.exe", "discord.exe", "zoom.exe",
    # медиа и разработка
    "vlc.exe", "mpc-hc64.exe", "obs64.exe", "obs32.exe", "code.exe", "devenv.exe",
    "blender.exe", "lm studio.exe", "ollama app.exe", "ollama.exe",
    "python.exe", "pythonw.exe", "gameboost.exe",
    # оверлеи драйвера
    "nvcontainer.exe", "nvidia share.exe", "nvidia overlay.exe", "radeonsoftware.exe",
]

# магазины и лаунчеры игр: сами по себе не игры
LAUNCHERS = [
    "steam.exe", "epicgameslauncher.exe", "battle.net.exe", "galaxyclient.exe", "eadesktop.exe", "origin.exe",
    "ubisoftconnect.exe", "upc.exe", "riotclientux.exe", "riotclientuxrender.exe", "rockstar-launcher.exe",
    "xboxpcapp.exe", "itch.exe", "playnite.desktopapp.exe",
]
# добавлено в декабре 2026: в списках прошлых версий этого нет, дописываем один раз (см. Store.load)
EXCLUSIONS_2026_12 = LAUNCHERS + [
    "arc.exe", "browser.exe", "yandex.exe", "librewolf.exe", "waterfox.exe", "zen.exe", "thorium.exe",
    "photoshop.exe", "illustrator.exe", "afterfx.exe", "adobe premiere pro.exe", "adobe media encoder.exe",
    "lightroom.exe", "resolve.exe", "davinciresolve.exe", "capcut.exe", "figma.exe", "krita.exe", "gimp.exe",
    "vegas180.exe", "topaz video ai.exe", "wallpaper32.exe", "wallpaper64.exe", "potplayermini64.exe", "mpv.exe",
    "spotify.exe", "slack.exe", "handbrake.exe",
]
DEFAULT_EXCLUSIONS = DEFAULT_EXCLUSIONS + EXCLUSIONS_2026_12


# Linux: имена процессов (psutil обрезает их до 15 символов), которые не считаются играми
LINUX_EXCLUSIONS = [
    "firefox", "firefox-bin", "firefox-esr", "chrome", "chromium", "chromium-browse", "brave", "brave-browser",
    "opera", "vivaldi-bin", "microsoft-edge", "gnome-shell", "xorg", "xwayland", "plasmashell", "kwin_x11",
    "kwin_wayland", "mutter", "nautilus", "gnome-terminal-", "konsole", "code", "slack", "discord", "telegram-deskto",
    "steam", "steamwebhelper", "lutris", "heroic", "resolve", "krita", "inkscape", "kdenlive", "spotify", "zen",
    "librewolf", "zoom", "teams-for-linux", "obs", "vlc", "mpv", "blender", "gimp", "thunderbird", "soffice.bin", "evince",
    "steamwebhelper", "steam", "gamescope", "pipewire", "wireplumber", "pulseaudio", "ollama", "lm-studio",
    "python", "python3", "playboosted", "snapd", "packagekitd", "tracker-miner-f",
]
if os.name != "nt":
    DEFAULT_EXCLUSIONS = DEFAULT_EXCLUSIONS + LINUX_EXCLUSIONS

LEGACY_NAME = "GameBoost"        # прежнее название программы: оттуда переносим настройки


def data_dir() -> Path:
    base = os.environ.get("APPDATA") or os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    p = Path(base) / APP_NAME
    if not p.exists():
        old = Path(base) / LEGACY_NAME
        p.mkdir(parents=True, exist_ok=True)
        if old.is_dir():                       # первый запуск после переименования: переносим настройки и игры
            import shutil
            for f in old.glob("*.json"):
                try:
                    shutil.copy2(f, p / f.name)
                except OSError:
                    pass
    p.mkdir(parents=True, exist_ok=True)
    return p


def atomic_write_json(path: Path, data) -> None:
    path = Path(path)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(json.dumps(data, ensure_ascii=False, indent=2))
        f.flush()
        os.fsync(f.fileno())          # иначе при внезапном отключении питания файл может остаться пустым
    os.replace(tmp, path)


def write_with_backup(path: Path, data) -> None:
    """Как atomic_write_json, но прошлая исправная версия остаётся рядом в .bak. Если ничего не поменялось, не пишет."""
    path = Path(path)
    bad = object()
    old = read_json(path, bad)
    if old is not bad and old == data:
        return
    if old is not bad:
        try:
            os.replace(path, path.with_suffix(path.suffix + ".bak"))
        except OSError:
            pass
    atomic_write_json(path, data)


def read_with_backup(path: Path, kind: type, default):
    """Файл, а если он побился или пропал, запасная копия."""
    path = Path(path)
    for p in (path, path.with_suffix(path.suffix + ".bak")):
        data = read_json(p, None)
        if isinstance(data, kind):
            return data
    return default


def read_json(path: Path, default):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return default


def win_basename(path: str) -> str:
    """Имя файла из пути в стиле Windows (работает и с / и с \\)."""
    return re.split(r"[\\/]", path.rstrip("\\/"))[-1]


def make_id(key: str) -> str:
    return hashlib.sha1(key.lower().replace("/", "\\").encode("utf-8", "ignore")).hexdigest()[:12]


# режимы питания, те же три, что в самой системе
MODE_SAVER, MODE_BALANCED, MODE_MAX = "saver", "balanced", "max"
MODES = (MODE_SAVER, MODE_BALANCED, MODE_MAX)
OLD_MODES = {"auto": MODE_SAVER, "quiet": MODE_SAVER, "game": MODE_MAX}   # прошлые версии: Авто / Тихий / Игра


@dataclass
class Settings:
    mode: str = MODE_BALANCED         # режим питания, выбранный человеком; запуск игры его не меняет
    cpu_ac: int = 100                 # лимит процессора от сети, %: общий для всех режимов
    cpu_dc: int = 100                 # то же от батареи
    poll_interval: float = 2.0        # период опроса, сек
    gpu_threshold: float = 25.0       # порог нагрузки 3D-движка GPU для процесса, %
    gpu_hold_sec: float = 8.0         # сколько держать порог, чтобы счесть процесс игрой
    live_detect: bool = True          # ловить неизвестные игры по нагрузке
    ask_unknown: bool = True          # спрашивать, добавить ли пойманную игру
    restore_on_exit: bool = True      # при выходе вернуть обычное питание
    autostart: bool = False
    watchdog: bool = False            # перезапуск через планировщик каждые 5 минут
    theme: str = "light"              # light | dark
    last_scan: float = 0.0            # unix-время последнего скана игр
    language: str = "auto"            # auto | ru | en
    backdrop: str = "aurora"          # aurora (встроенный градиент) | acrylic | mica | off
    tariff: float = 0.0               # цена 1 кВт·ч, вводит пользователь
    currency: str = ""                # обозначение валюты, например ₸, ₽, $
    energy_wh: float = 0.0            # накоплено с последнего сброса
    energy_since: str = ""            # дата последнего сброса (ISO)
    tooltips: bool = True             # всплывающие подсказки при наведении
    overlay: bool = False             # оверлей поверх игры: FPS, частоты, температуры
    oc_ack: bool = False              # пользователь один раз согласился с рисками разгона
    oc_level: int = 0                 # разгон GPU: 0 выкл, 1 Low 3%, 2 Medium 5%, 3 High 7%, 4 Critical 10%
    fan_level: int = 0                # кулер: 0 Авто, 1 Низкий, 2 Средний, 3 Максимум
    fan_dirty: bool = False           # мы переключали кулер и ещё не вернули Авто (переживает падение программы)
    oc_dirty: bool = False            # мы ставили разгон и ещё не подтвердили его снятие (переживает падение программы)
    smart: bool = True                # «Умный режим»: программа решает сама (выключено = прежнее поведение)
    clock_dirty: bool = False         # прошлая версия ограничила частоту видеокарты и не сняла: снимаем при запуске
    ui_ver: int = 0                   # версия оформления; 0 = файл от старой сборки
    # --- антидребезг мыши ---
    mouse_enabled: bool = False
    mouse_left_ms: int = 50           # 0 = для этой кнопки фильтр выключен
    mouse_right_ms: int = 0
    mouse_middle_ms: int = 0
    mouse_pause_in_games: bool = True # выключать фильтр, пока запущена игра
    mouse_blocked_total: int = 0
    mouse_blocked_today: int = 0
    mouse_day: str = ""
    tasks_ver: int = 0                # задача «Автоперезапуск» пересоздана с работой от батареи
    excl_ver: int = 0                 # какие пополнения списка исключений уже добавлены
    # питание, каким оно было до нас: возвращаем при выходе. Хранится на диске, чтобы пережить сбой и выключение
    orig_saved: bool = False
    orig_overlay: str = ""            # "" = система не сказала, возвращаем сбалансированный
    orig_cpu_ac: int = 100
    orig_cpu_dc: int = 100


LIMITS = {"cpu_ac": (5, 100), "cpu_dc": (5, 100), "orig_cpu_ac": (5, 100), "orig_cpu_dc": (5, 100),
          "poll_interval": (0.5, 60), "gpu_threshold": (1, 100), "gpu_hold_sec": (0, 600), "fan_level": (0, 3),
          "oc_level": (0, 3),      # Critical не запоминаем
          "tariff": (0, 1_000_000), "mouse_left_ms": (0, 300), "mouse_right_ms": (0, 300),
          "mouse_middle_ms": (0, 300)}
CHOICES = {"theme": ("light", "dark"), "backdrop": ("aurora", "acrylic", "mica", "off"), "language": ("auto", "ru", "en")}


def clean_fields(cls, raw: dict) -> dict:
    """Оставляет из файла только годные значения: неверный тип или бессмыслица не должны мешать запуску, вместо них
    берётся значение по умолчанию; число за пределами прижимается к пределу."""
    import math
    out = {}
    for f in fields(cls):
        if f.name not in raw:
            continue
        v, kind = raw[f.name], str(f.type)
        if kind == "bool":
            if not isinstance(v, (bool, int)):
                continue
            v = bool(v)
        elif kind in ("int", "float"):
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
                continue
            v = int(v) if kind == "int" else float(v)
            if f.name in LIMITS and cls is Settings:
                lo, hi = LIMITS[f.name]
                v = type(v)(max(lo, min(hi, v)))
        elif kind == "str":
            if not isinstance(v, str) or (cls is Settings and f.name in CHOICES and v not in CHOICES[f.name]):
                continue
        elif kind == "list":
            if not isinstance(v, list):
                continue
            v = [x for x in v if isinstance(x, str) and x]
        out[f.name] = v
    return out


@dataclass
class Game:
    id: str
    name: str
    exes: list = field(default_factory=list)
    folder: str = ""
    source: str = "manual"            # steam | epic | gog | folder | manual
    api: str = ""
    enabled: bool = True
    # умный режим: что программа выучила про эту игру
    smart_off: bool = False           # «Не трогай эту игру»: умный режим её не касается
    oc_level: int = -1                # запомненный разгон для игры: -1 нет, 0..3
    oc_ceiling: int = 4               # потолок разгона, который игра выдержала (снижается при нагреве и сбоях)


class Store:
    """Потокобезопасное хранилище настроек, игр и исключений."""

    def __init__(self, directory: Path | None = None):
        self.dir = Path(directory) if directory else data_dir()
        self.dir.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.settings = Settings()
        self.games: dict[str, Game] = {}
        self.exclusions: list[str] = list(DEFAULT_EXCLUSIONS)
        self.hidden: set[str] = set()  # игры, которые пользователь удалил: скан не возвращает
        self.load()

    # --- загрузка / сохранение ---
    def load(self) -> None:
        with self.lock:
            s = read_with_backup(self.dir / "settings.json", dict, {})
            self.settings = Settings(**clean_fields(Settings, s))
            if self.settings.ui_ver < 3:            # прошлые сборки сохранили mica/acrylic: один раз переводим на встроенный градиент
                self.settings.backdrop = "aurora"
                self.settings.ui_ver = 3
            self.settings.mode = OLD_MODES.get(self.settings.mode, self.settings.mode)
            if self.settings.mode not in MODES:
                self.settings.mode = MODE_BALANCED
            self.games = {}
            for g in read_with_backup(self.dir / "games.json", list, []):
                try:
                    game = Game(**clean_fields(Game, g))
                    self.games[game.id] = game
                except (TypeError, AttributeError):
                    continue
            ex = read_with_backup(self.dir / "exclusions.json", list, None)
            if ex is not None:
                self.exclusions = [x.lower() for x in ex if isinstance(x, str)]
            self.hidden = {x for x in read_with_backup(self.dir / "hidden.json", list, []) if isinstance(x, str)}
            if self.settings.excl_ver < 1:          # новые программы в исключения: один раз, удалённое человеком не вернётся
                self.settings.excl_ver = 1
                for g in list(self.games.values()):  # лаунчеры, которые скан прошлых версий принял за игры
                    if g.source != "manual" and g.exes and all(win_basename(e).lower() in LAUNCHERS for e in g.exes):
                        del self.games[g.id]
                own = {win_basename(e).lower() for g in self.games.values() for e in g.exes}
                self.exclusions += [n for n in EXCLUSIONS_2026_12 if n not in self.exclusions and n not in own]

    def save(self) -> None:
        with self.lock:
            write_with_backup(self.dir / "settings.json", asdict(self.settings))
            write_with_backup(self.dir / "games.json", [asdict(g) for g in self.games.values()])
            write_with_backup(self.dir / "exclusions.json", sorted(set(self.exclusions)))
            write_with_backup(self.dir / "hidden.json", sorted(self.hidden))

    # --- игры ---
    def add_game(self, game: Game) -> Game:
        with self.lock:
            self.hidden.discard(game.id)
            old = self.games.get(game.id)
            if old:  # обновляем, но сохраняем выбор пользователя и то, что выучил умный режим
                game.enabled = old.enabled
                for f in ("smart_off", "oc_level", "oc_ceiling"):
                    setattr(game, f, getattr(old, f))
                if old.source == "manual":
                    game.source = "manual"
            self.games[game.id] = game
            # если пользователь добавил игру, которая была в исключениях, исключение снимаем
            for exe in game.exes:
                self.remove_exclusion(win_basename(exe), save=False)
            self.save()
            return game

    def remove_game(self, game_id: str) -> None:
        with self.lock:
            if self.games.pop(game_id, None) is not None:
                self.hidden.add(game_id)
                self.save()

    def set_enabled(self, game_id: str, enabled: bool) -> None:
        with self.lock:
            if game_id in self.games:
                self.games[game_id].enabled = enabled
                self.save()

    def rename_game(self, game_id: str, name: str) -> None:
        with self.lock:
            if game_id in self.games and name.strip():
                self.games[game_id].name = name.strip()
                self.save()

    def merge_scan(self, found: list[Game]) -> tuple[int, int]:
        """Добавляет найденные сканом игры. Возвращает (новых, обновлённых)."""
        new = upd = 0
        with self.lock:
            for g in found:
                if g.id in self.hidden:
                    continue
                old = self.games.get(g.id)
                if old:
                    old.exes = g.exes or old.exes
                    old.api = g.api or old.api
                    old.folder = g.folder or old.folder
                    upd += 1
                else:
                    self.games[g.id] = g
                    new += 1
            self.save()
        return new, upd

    def games_with_exe(self, name: str) -> list[str]:
        """Названия игр, у которых среди exe есть процесс с таким именем."""
        n = name.lower()
        with self.lock:
            return [g.name for g in self.games.values() if any(win_basename(e).lower() == n for e in g.exes)]

    def remove_games_by_exe_name(self, name: str) -> list[str]:
        n = name.lower()
        removed = []
        with self.lock:
            for g in list(self.games.values()):
                if any(win_basename(e).lower() == n for e in g.exes):
                    del self.games[g.id]
                    self.hidden.add(g.id)
                    removed.append(g.name)
            if removed:
                self.save()
        return removed

    def games_for_exe(self, name: str) -> list:
        n = name.lower()
        with self.lock:
            return [g for g in self.games.values() if any(win_basename(e).lower() == n for e in g.exes)]

    def unlist_by_exe_name(self, name: str) -> list[str]:
        """«Вернуть»: добавленные вручную игры убираем из списка (без чёрного списка скана),
        найденные сканом остаются."""
        n = name.lower()
        done = []
        with self.lock:
            for g in list(self.games.values()):
                if any(win_basename(e).lower() == n for e in g.exes):
                    if g.source == "manual":
                        del self.games[g.id]
                    done.append(g.name)
            if done:
                self.save()
        return done

    # --- исключения ---
    def add_exclusion(self, name: str) -> None:
        name = name.strip().lower()
        if not name:
            return
        if os.name == "nt" and not name.endswith(".exe"):
            name += ".exe"
        with self.lock:
            if name not in self.exclusions:
                self.exclusions.append(name)
            self.save()

    def remove_exclusion(self, name: str, save: bool = True) -> None:
        name = name.strip().lower()
        with self.lock:
            if name in self.exclusions:
                self.exclusions.remove(name)
                if save:
                    self.save()

    def is_excluded(self, name: str) -> bool:
        return name.lower() in self.exclusions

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
APP_VERSION = "1.0.0"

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


# Linux: имена процессов (psutil обрезает их до 15 символов), которые не считаются играми
LINUX_EXCLUSIONS = [
    "firefox", "firefox-bin", "firefox-esr", "chrome", "chromium", "chromium-browse", "brave", "brave-browser",
    "opera", "vivaldi-bin", "microsoft-edge", "gnome-shell", "xorg", "xwayland", "plasmashell", "kwin_x11",
    "kwin_wayland", "mutter", "nautilus", "gnome-terminal-", "konsole", "code", "slack", "discord", "telegram-deskto",
    "zoom", "teams-for-linux", "obs", "vlc", "mpv", "blender", "gimp", "thunderbird", "soffice.bin", "evince",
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
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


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


@dataclass
class Settings:
    mode: str = "auto"                # auto | game | quiet
    quiet_cpu_ac: int = 30            # лимит CPU в тихом режиме от сети, %
    quiet_cpu_dc: int = 30            # то же от батареи
    game_cpu_ac: int = 100
    game_cpu_dc: int = 100
    poll_interval: float = 2.0        # период опроса, сек
    gpu_threshold: float = 25.0       # порог нагрузки 3D-движка GPU для процесса, %
    gpu_hold_sec: float = 8.0         # сколько держать порог, чтобы счесть процесс игрой
    release_delay_sec: float = 6.0    # пауза после закрытия игры перед тихим режимом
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
    clock_dirty: bool = False         # мы ограничивали частоту видеокарты и ещё не сняли (переживает падение)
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


@dataclass
class Game:
    id: str
    name: str
    exes: list = field(default_factory=list)
    folder: str = ""
    source: str = "manual"            # steam | epic | gog | folder | manual
    api: str = ""
    enabled: bool = True
    profile: str = "full"             # full: игровой режим; light: энергосбережение, но CPU без лимита
    # умный режим: что программа выучила про эту игру
    profile_by: str = ""              # "" | user (выбрал человек, умный режим не трогает) | smart
    smart_class: str = ""             # "" не решено | light | heavy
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
            s = read_json(self.dir / "settings.json", {})
            if not isinstance(s, dict):
                s = {}
            known = {f.name for f in fields(Settings)}
            try:
                self.settings = Settings(**{k: v for k, v in s.items() if k in known})
            except TypeError:
                self.settings = Settings()
            if self.settings.ui_ver < 3:            # прошлые сборки сохранили mica/acrylic: один раз переводим на встроенный градиент
                self.settings.backdrop = "aurora"
                self.settings.ui_ver = 3
            self.settings.oc_level = max(0, min(int(self.settings.oc_level or 0), 3))   # Critical не запоминаем
            self.games = {}
            raw_games = read_json(self.dir / "games.json", [])
            for g in raw_games if isinstance(raw_games, list) else []:
                try:
                    game = Game(**{k: v for k, v in g.items() if k in {f.name for f in fields(Game)}})
                    self.games[game.id] = game
                except (TypeError, AttributeError):
                    continue
            ex = read_json(self.dir / "exclusions.json", None)
            if isinstance(ex, list):
                self.exclusions = [str(x).lower() for x in ex]
            hid = read_json(self.dir / "hidden.json", [])
            self.hidden = set(hid) if isinstance(hid, list) else set()

    def save(self) -> None:
        with self.lock:
            atomic_write_json(self.dir / "settings.json", asdict(self.settings))
            atomic_write_json(self.dir / "games.json", [asdict(g) for g in self.games.values()])
            atomic_write_json(self.dir / "exclusions.json", sorted(set(self.exclusions)))
            atomic_write_json(self.dir / "hidden.json", sorted(self.hidden))

    # --- игры ---
    def add_game(self, game: Game) -> Game:
        with self.lock:
            self.hidden.discard(game.id)
            old = self.games.get(game.id)
            if old:  # обновляем, но сохраняем выбор пользователя и то, что выучил умный режим
                game.enabled = old.enabled
                game.profile = old.profile
                for f in ("profile_by", "smart_class", "smart_off", "oc_level", "oc_ceiling"):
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

    def set_profile(self, game_id: str, profile: str) -> None:
        with self.lock:
            if game_id in self.games and profile in ("full", "light"):
                self.games[game_id].profile = profile
                self.games[game_id].profile_by = "user"     # выбор человека умный режим больше не меняет
                self.save()

    def set_profile_by_exe(self, name: str, profile: str) -> list[str]:
        n = name.lower()
        done = []
        with self.lock:
            for g in self.games.values():
                if any(win_basename(e).lower() == n for e in g.exes):
                    g.profile = profile
                    g.profile_by = "user"
                    done.append(g.name)
            if done:
                self.save()
        return done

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
        найденные сканом остаются, но снова становятся обычными (профиль full)."""
        n = name.lower()
        done = []
        with self.lock:
            for g in list(self.games.values()):
                if any(win_basename(e).lower() == n for e in g.exes):
                    if g.source == "manual":
                        del self.games[g.id]
                    else:
                        g.profile = "full"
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

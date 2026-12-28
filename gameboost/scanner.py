"""Поиск установленных игр: лаунчеры, типовые папки, анализ exe по импортам графических API."""
from __future__ import annotations

import json
import logging
from .i18n import tr
import os
import re
import string
import sys
from pathlib import Path
from typing import Callable

from .config import LAUNCHERS, Game, make_id

log = logging.getLogger("gameboost.scanner")

JUNK = ("unins", "uninst", "setup", "install", "redist", "vcredist", "vc_redist", "dxsetup", "dotnet",
        "crashhandler", "crashreport", "crashpad", "createdump", "cefsubprocess", "easyanticheat",
        "beservice", "prereq", "oalinst", "notification_helper", "updater", "cleanup", "7z", "ndp4",
        "directx", "physx", "msedgewebview", "webview2", "eac_launcher", "battleye")
SKIP_DIRS = {"_commonredist", "redist", "redistributables", "__installer", "easyanticheat", "mono",
             "monobleedingedge", "directx", "dotnet", "vcredist", "thirdparty", "crashreportclient",
             "__pycache__", "$recycle.bin", "system volume information"}
STEAM_SKIP_NAMES = ("steamworks common", "proton", "steam linux runtime", "steamvr")

# (подстрока, метка API, приоритет): больший приоритет побеждает
API_MARKS = [
    (b"libvulkan.so", "Vulkan", 5), (b"libgl.so", "OpenGL", 1), (b"libegl.so", "OpenGL", 1), (b"libsdl2", "SDL", 1),

    (b"d3d12", "DirectX 12", 6), (b"vulkan-1", "Vulkan", 5), (b"d3d11", "DirectX 11", 4),
    (b"d3d10", "DirectX 10", 3), (b"d3d9", "DirectX 9", 2), (b"opengl32", "OpenGL", 1),
    (b"ddraw", "DirectDraw", 1),
]
MIN_EXE_SIZE = 300 * 1024
RAW_SCAN_LIMIT = 200 * 1024 * 1024


_LINUX = sys.platform.startswith("linux")
NATIVE_SKIP_EXT = (".so", ".dll", ".a", ".py", ".txt", ".json", ".pak", ".dat", ".png", ".ogg", ".jar", ".lua", ".md",
                   ".cfg", ".ini", ".xml", ".bin.old", ".dylib", ".exe")


def _maybe_native(e) -> bool:
    """Линукс: исполняемый ELF-файл заметного размера (не библиотека)."""
    n = e.name.lower()
    if ".so" in n or n.endswith(NATIVE_SKIP_EXT):
        return False
    try:
        if not os.access(e.path, os.X_OK) or e.stat().st_size < MIN_EXE_SIZE:
            return False
    except OSError:
        return False
    from . import linux
    return linux.is_elf(e.path)


def is_junk(name: str) -> bool:
    n = name.lower()
    if n in LAUNCHERS:
        return True
    return any(k in n for k in JUNK)


def _api_from_dlls(dlls) -> str:
    best = ("", 0)
    for d in dlls:
        d = d.lower() if isinstance(d, str) else d.decode("ascii", "ignore").lower()
        for mark, label, prio in API_MARKS:
            if mark.decode() in d and prio > best[1]:
                best = (label, prio)
    return best[0]


def detect_api(path: str, raw_fallback: bool = True) -> str:
    """Определяет графический API по импортам PE; запасной вариант: поиск строк в файле."""
    try:
        import pefile
        pe = pefile.PE(path, fast_load=True)
        pe.parse_data_directories([pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_IMPORT"]])
        dlls = [e.dll for e in getattr(pe, "DIRECTORY_ENTRY_IMPORT", [])]
        pe.close()
        api = _api_from_dlls(dlls)
        if api:
            return api
    except Exception:  # noqa: BLE001
        pass
    if not raw_fallback:
        return ""
    try:
        if os.path.getsize(path) > RAW_SCAN_LIMIT:
            return ""
        best = ("", 0)
        tail = b""
        with open(path, "rb") as f:
            while True:
                chunk = f.read(16 * 1024 * 1024)
                if not chunk:
                    break
                data = (tail + chunk).lower()
                for mark, label, prio in API_MARKS:
                    if prio > best[1] and mark in data:
                        best = (label, prio)
                tail = chunk[-16:]
        return best[0]
    except OSError:
        return ""


def engine_marker(exe: str) -> str:
    """Признаки игрового движка рядом с exe."""
    d = os.path.dirname(exe)
    stem = os.path.splitext(os.path.basename(exe))[0]
    try:
        entries = {e.lower() for e in os.listdir(d)}
    except OSError:
        return ""
    if "unityplayer.dll" in entries or "unityplayer.so" in entries or f"{stem.lower()}_data" in entries:
        return "Unity"
    if any(e.endswith(".pck") for e in entries):
        return "Godot"
    if "-win64-shipping" in stem.lower() or "-wingdk-shipping" in stem.lower():
        return "Unreal"
    if "steam_api64.dll" in entries or "steam_api.dll" in entries or "gameassembly.dll" in entries:
        return "Игра"
    return ""


def find_exes(folder: str, max_depth: int = 3, max_entries: int = 6000) -> list[str]:
    out: list[str] = []
    seen = 0
    stack = [(folder, 0)]
    while stack:
        d, depth = stack.pop()
        try:
            with os.scandir(d) as it:
                for e in it:
                    seen += 1
                    if seen > max_entries:
                        return out
                    try:
                        if e.is_dir(follow_symlinks=False):
                            if depth < max_depth and e.name.lower() not in SKIP_DIRS and not e.name.startswith("."):
                                stack.append((e.path, depth + 1))
                        elif e.name.lower().endswith(".exe") and not is_junk(e.name):
                            if e.stat().st_size >= MIN_EXE_SIZE:
                                out.append(e.path)
                        elif _LINUX and _maybe_native(e) and not is_junk(e.name):
                            out.append(e.path)
                    except OSError:
                        continue
        except OSError:
            continue
    return out


def analyze_folder(folder: str, name: str, source: str, extra_exes: list[str] | None = None) -> Game | None:
    """Ищет в папке исполняемые файлы игры. None, если ничего похожего на игру нет."""
    cands = list(dict.fromkeys((extra_exes or []) + find_exes(folder)))
    cands = [c for c in cands if os.path.isfile(c) and not is_junk(os.path.basename(c))]
    cands.sort(key=lambda p: -os.path.getsize(p))
    good: list[str] = []
    apis: list[str] = []
    for i, exe in enumerate(cands[:12]):
        api = detect_api(exe, raw_fallback=i < 6)
        marker = engine_marker(exe)
        if api or marker:
            good.append(exe)
            apis.append(api or marker)
    if not good:
        return None
    if any("launcher" not in os.path.basename(g).lower() for g in good):      # рядом есть сама игра: лаунчер не нужен
        keep = [(g, a) for g, a in zip(good, apis) if "launcher" not in os.path.basename(g).lower()]
        good, apis = [g for g, _ in keep], [a for _, a in keep]
    order = {l: p for _, l, p in API_MARKS}
    api = max(apis, key=lambda a: order.get(a, 0))
    return Game(id=make_id(folder), name=name, exes=good[:8], folder=folder, source=source, api=api)


# ---------------------------------------------------------------- лаунчеры
def parse_vdf_paths(text: str) -> list[str]:
    return [m.replace("\\\\", "\\") for m in re.findall(r'"path"\s+"([^"]+)"', text)]


def _acf_field(text: str, key: str) -> str:
    m = re.search(rf'"{key}"\s+"([^"]*)"', text)
    return m.group(1) if m else ""


def steam_roots() -> list[str]:
    roots = []
    if sys.platform == "win32":
        try:
            import winreg
            for hive, sub, val in ((winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
                                   (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath")):
                try:
                    with winreg.OpenKey(hive, sub) as k:
                        roots.append(str(winreg.QueryValueEx(k, val)[0]).replace("/", "\\"))
                except OSError:
                    pass
        except ImportError:
            pass
    if sys.platform.startswith("linux"):
        from . import linux
        roots += linux.steam_roots_linux()
    for pf in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles")):
        if pf:
            roots.append(os.path.join(pf, "Steam"))
    return [r for r in dict.fromkeys(roots) if os.path.isdir(r)]


def scan_steam(roots: list[str] | None = None, progress: Callable[[str], None] | None = None) -> list[Game]:
    games: list[Game] = []
    libs: list[str] = []
    for root in (roots if roots is not None else steam_roots()):
        libs.append(root)
        vdf = os.path.join(root, "steamapps", "libraryfolders.vdf")
        try:
            libs += parse_vdf_paths(Path(vdf).read_text(encoding="utf-8", errors="ignore"))
        except OSError:
            pass
    for lib in dict.fromkeys(os.path.normpath(l) for l in libs):
        sa = os.path.join(lib, "steamapps")
        try:
            manifests = [f for f in os.listdir(sa) if f.startswith("appmanifest_") and f.endswith(".acf")]
        except OSError:
            continue
        for mf in manifests:
            try:
                text = Path(sa, mf).read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            name, inst = _acf_field(text, "name"), _acf_field(text, "installdir")
            if not name or not inst or any(s in name.lower() for s in STEAM_SKIP_NAMES):
                continue
            folder = os.path.join(sa, "common", inst)
            if not os.path.isdir(folder):
                continue
            if progress:
                progress(f"Steam: {name}")
            g = analyze_folder(folder, name, "steam")
            if g:
                games.append(g)
    return games


def scan_epic(manifest_dir: str | None = None, progress=None) -> list[Game]:
    d = manifest_dir or os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"),
                                     "Epic", "EpicGamesLauncher", "Data", "Manifests")
    games: list[Game] = []
    try:
        files = [f for f in os.listdir(d) if f.endswith(".item")]
    except OSError:
        return games
    for f in files:
        try:
            data = json.loads(Path(d, f).read_text(encoding="utf-8", errors="ignore"))
        except (OSError, ValueError):
            continue
        cats = [c.lower() for c in data.get("AppCategories", [])]
        if cats and "games" not in cats:
            continue
        loc, name = data.get("InstallLocation", ""), data.get("DisplayName", "")
        if not loc or not name or not os.path.isdir(loc):
            continue
        launch = data.get("LaunchExecutable", "")
        extra = [os.path.join(loc, launch)] if launch else []
        if progress:
            progress(f"Epic: {name}")
        g = analyze_folder(loc, name, "epic", extra_exes=extra)
        if g:
            games.append(g)
    return games


def scan_gog(progress=None) -> list[Game]:
    games: list[Game] = []
    if sys.platform != "win32":
        return games
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\GOG.com\Games") as root:
            i = 0
            while True:
                try:
                    sub = winreg.EnumKey(root, i)
                except OSError:
                    break
                i += 1
                with winreg.OpenKey(root, sub) as k:
                    try:
                        name = winreg.QueryValueEx(k, "gameName")[0]
                        path = winreg.QueryValueEx(k, "path")[0]
                    except OSError:
                        continue
                    try:
                        exe = winreg.QueryValueEx(k, "exe")[0]
                    except OSError:
                        exe = ""
                if os.path.isdir(path):
                    if progress:
                        progress(f"GOG: {name}")
                    g = analyze_folder(path, name, "gog", extra_exes=[exe] if exe else None)
                    if g:
                        games.append(g)
    except OSError:
        pass
    return games


def common_roots() -> list[str]:
    names = [r"Games", r"Game", r"Игры", r"XboxGames", r"Program Files\EA Games",
             r"Program Files (x86)\Origin Games", r"Program Files\Epic Games",
             r"Program Files (x86)\Ubisoft\Ubisoft Game Launcher\games", r"Program Files\Ubisoft\Ubisoft Game Launcher\games",
             r"Program Files (x86)\GOG Galaxy\Games", r"GOG Games", r"Program Files\Battle.net",
             r"Program Files (x86)\Battle.net"]
    roots = []
    if sys.platform.startswith("linux"):
        from . import linux
        return linux.common_roots_linux()
    if sys.platform == "win32":
        drives = [f"{c}:\\" for c in string.ascii_uppercase if os.path.exists(f"{c}:\\")]
    else:
        drives = []
    for dr in drives:
        for n in names:
            p = os.path.join(dr, n)
            if os.path.isdir(p):
                roots.append(p)
    return roots


def scan_root(root: str, source: str = "folder", progress=None) -> list[Game]:
    """Каждая подпапка корня считается отдельной игрой."""
    games: list[Game] = []
    try:
        subs = [e for e in os.scandir(root) if e.is_dir(follow_symlinks=False) and not e.name.startswith(".")]
    except OSError:
        return games
    for e in subs:
        if progress:
            progress(tr("Папка: {name}", name=e.name))
        g = analyze_folder(e.path, e.name, source)
        if g:
            games.append(g)
    return games


def scan_folder(path: str, progress=None) -> list[Game]:
    """Для «Добавить папку». Если папка сама игра, добавляем её, иначе считаем корнем с играми."""
    path = os.path.normpath(path)
    direct = [f for f in (os.path.join(path, n) for n in os.listdir(path))
              if f.lower().endswith(".exe") and os.path.isfile(f) and not is_junk(os.path.basename(f))] \
        if os.path.isdir(path) else []
    if direct:
        g = analyze_folder(path, os.path.basename(path) or path, "folder")
        return [g] if g else []
    found = scan_root(path, "folder", progress)
    if not found:
        g = analyze_folder(path, os.path.basename(path) or path, "folder")
        return [g] if g else []
    return found


def game_from_exe(exe: str, name: str | None = None) -> Game:
    """Для «Добавить игру» вручную: доверяем пользователю, не требуем признаков игры."""
    exe = os.path.normpath(exe)
    folder = os.path.dirname(exe)
    return Game(id=make_id(exe), name=name or os.path.splitext(os.path.basename(exe))[0],
                exes=[exe], folder=folder, source="manual",
                api=detect_api(exe) or engine_marker(exe) or "")


def full_scan(progress: Callable[[str], None] | None = None, steam=None, epic_dir=None,
              extra_roots=None, use_gog: bool = True) -> list[Game]:
    found: dict[str, Game] = {}

    def add(gs):
        for g in gs:
            found.setdefault(g.id, g)

    add(scan_steam(steam, progress))
    add(scan_epic(epic_dir, progress))
    if use_gog:
        add(scan_gog(progress))
    for r in (extra_roots if extra_roots is not None else common_roots()):
        add(scan_root(r, "folder", progress))
    return list(found.values())

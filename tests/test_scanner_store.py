import json
import os

from gameboost import scanner
from gameboost.config import Game, Store, make_id


def fake_exe(path, dlls=(b"d3d11.dll",), size=400 * 1024):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    body = b"MZ" + b"\0" * 100 + b" ".join(dlls)
    with open(path, "wb") as f:
        f.write(body + b"\0" * (size - len(body)))


def test_vdf_paths():
    txt = '"libraryfolders"\n{\n "0"\n {\n  "path"\t\t"C:\\\\Program Files (x86)\\\\Steam"\n }\n "1" { "path" "D:\\\\SteamLibrary" }\n}'
    assert scanner.parse_vdf_paths(txt) == [r"C:\Program Files (x86)\Steam", r"D:\SteamLibrary"]


def test_detect_api_raw(tmp_path):
    p = str(tmp_path / "g.exe")
    fake_exe(p, dlls=(b"D3D12.dll", b"d3d11.dll"))
    assert scanner.detect_api(p) == "DirectX 12"
    p2 = str(tmp_path / "h.exe")
    fake_exe(p2, dlls=(b"vulkan-1.dll",))
    assert scanner.detect_api(p2) == "Vulkan"
    p3 = str(tmp_path / "office.exe")
    fake_exe(p3, dlls=(b"kernel32.dll",))
    assert scanner.detect_api(p3) == ""


def test_steam_scan(tmp_path):
    steam = tmp_path / "Steam"
    lib2 = tmp_path / "Lib2"
    (steam / "steamapps").mkdir(parents=True)
    (lib2 / "steamapps" / "common" / "Doom").mkdir(parents=True)
    (steam / "steamapps" / "libraryfolders.vdf").write_text(
        '"libraryfolders" { "0" { "path" "%s" } "1" { "path" "%s" } }' % (
            str(steam).replace("\\", "\\\\"), str(lib2).replace("\\", "\\\\")))
    (lib2 / "steamapps" / "appmanifest_1.acf").write_text('"AppState" { "name" "DOOM" "installdir" "Doom" }')
    (lib2 / "steamapps" / "appmanifest_2.acf").write_text('"AppState" { "name" "Proton 9" "installdir" "Proton" }')
    fake_exe(str(lib2 / "steamapps" / "common" / "Doom" / "doom.exe"), dlls=(b"vulkan-1.dll",))
    fake_exe(str(lib2 / "steamapps" / "common" / "Doom" / "unins000.exe"))
    games = scanner.scan_steam([str(steam)])
    assert len(games) == 1
    g = games[0]
    assert g.name == "DOOM" and g.api == "Vulkan" and g.source == "steam"
    assert [os.path.basename(e) for e in g.exes] == ["doom.exe"]


def test_epic_scan(tmp_path):
    m = tmp_path / "Manifests"
    m.mkdir()
    loc = tmp_path / "Epic" / "Fort"
    fake_exe(str(loc / "Fort.exe"), dlls=(b"d3d12.dll",))
    (m / "a.item").write_text(json.dumps({"DisplayName": "Fort", "InstallLocation": str(loc),
                                          "LaunchExecutable": "Fort.exe", "AppCategories": ["public", "games"]}))
    (m / "b.item").write_text(json.dumps({"DisplayName": "Tool", "InstallLocation": str(loc),
                                          "AppCategories": ["applications"]}))
    g = scanner.scan_epic(str(m))
    assert [x.name for x in g] == ["Fort"] and g[0].api == "DirectX 12"


def test_folder_scan_torrent_root_and_single(tmp_path):
    root = tmp_path / "Torrents"
    fake_exe(str(root / "GameA" / "bin" / "a.exe"), dlls=(b"d3d9.dll",))
    fake_exe(str(root / "GameB" / "b.exe"), dlls=(b"opengl32.dll",))
    fake_exe(str(root / "Notepad" / "np.exe"), dlls=(b"kernel32.dll",))
    found = scanner.scan_folder(str(root))
    assert sorted(g.name for g in found) == ["GameA", "GameB"]
    single = scanner.scan_folder(str(root / "GameB"))
    assert len(single) == 1 and single[0].name == "GameB"


def test_unity_marker_without_api(tmp_path):
    d = tmp_path / "U"
    fake_exe(str(d / "u.exe"), dlls=(b"kernel32.dll",))
    (d / "UnityPlayer.dll").write_bytes(b"x")
    g = scanner.analyze_folder(str(d), "U", "folder")
    assert g and g.api == "Unity"


def test_game_from_exe_manual_even_without_api(tmp_path):
    p = str(tmp_path / "weird.exe")
    fake_exe(p, dlls=(b"kernel32.dll",))
    g = scanner.game_from_exe(p, "Weird")
    assert g.exes == [os.path.normpath(p)] and g.source == "manual"


def test_store_roundtrip_and_hidden(tmp_path):
    s = Store(tmp_path)
    g = Game(id="a1", name="A", exes=["x.exe"], source="steam")
    new, _ = s.merge_scan([g])
    assert new == 1
    s.set_enabled("a1", False)
    s.remove_game("a1")
    assert s.merge_scan([g]) == (0, 0)        # удалённую скан не возвращает
    s.add_game(g)                              # а ручное добавление возвращает
    s2 = Store(tmp_path)
    assert "a1" in s2.games and s2.settings.cpu_ac == 100


def test_adding_game_removes_its_exclusion(tmp_path):
    s = Store(tmp_path)
    s.add_exclusion("mygame.exe")
    s.add_game(Game(id="z", name="Z", exes=[r"C:\g\mygame.exe"]))
    assert not s.is_excluded("mygame.exe")


def test_store_survives_corrupt_files(tmp_path):
    (tmp_path / "settings.json").write_text("{not json")
    (tmp_path / "games.json").write_text("42")
    s = Store(tmp_path)
    assert s.settings.mode == "balanced" and s.games == {}


def test_settings_migrated_from_old_gameboost_folder(tmp_path, monkeypatch):
    from gameboost import config
    monkeypatch.setenv("APPDATA", str(tmp_path))
    old = tmp_path / "GameBoost"
    old.mkdir()
    (old / "settings.json").write_text('{"quiet_cpu_ac": 50}', encoding="utf-8")
    d = config.data_dir()
    assert d.name == "PlayBoosted" and (d / "settings.json").read_text(encoding="utf-8") == '{"quiet_cpu_ac": 50}'


def test_old_mica_setting_migrated_to_aurora(tmp_path):
    import json
    from gameboost.config import Store
    (tmp_path / "settings.json").write_text(json.dumps({"backdrop": "mica"}), encoding="utf-8")
    st = Store(tmp_path)
    assert st.settings.backdrop == "aurora" and st.settings.ui_ver == 3
    st.settings.backdrop = "mica"; st.save()
    assert Store(tmp_path).settings.backdrop == "mica"       # осознанный выбор больше не трогаем


def test_settings_of_old_version_are_migrated(tmp_path):
    """Старые «Авто / Игра / Тихий» и лимит 30% не должны пережить обновление; пометки лёгких игр просто пропадают."""
    import json
    for old, new in (("auto", "saver"), ("quiet", "saver"), ("game", "max"), ("ерунда", "balanced")):
        (tmp_path / "settings.json").write_text(json.dumps(
            {"mode": old, "quiet_cpu_ac": 30, "quiet_cpu_dc": 30, "game_cpu_ac": 80, "theme": "dark"}), encoding="utf-8")
        (tmp_path / "games.json").write_text(json.dumps(
            [{"id": "m", "name": "Minecraft", "exes": ["javaw.exe"], "profile": "light", "profile_by": "smart",
              "smart_class": "light", "oc_level": 2}]), encoding="utf-8")
        st = Store(tmp_path)
        assert st.settings.mode == new and st.settings.theme == "dark"
        assert (st.settings.cpu_ac, st.settings.cpu_dc) == (100, 100)
        assert st.games["m"].oc_level == 2 and not hasattr(st.games["m"], "profile")
        st.save()
        assert "quiet_cpu_ac" not in (tmp_path / "settings.json").read_text(encoding="utf-8")


def test_broken_games_file_is_restored_from_backup(tmp_path):
    from gameboost.config import Game, Store
    s = Store(tmp_path)
    s.add_game(Game(id="a", name="A", exes=["C:/a.exe"]))
    s.rename_game("a", "B")
    (tmp_path / "games.json").write_text('[{"id":', encoding="utf-8")
    s = Store(tmp_path)
    assert list(s.games) == ["a"]
    s.save()                                               # битый файл не затирает исправную копию
    assert list(Store(tmp_path).games) == ["a"]


def test_new_exclusions_are_added_once(tmp_path):
    import json
    from gameboost.config import Store
    (tmp_path / "exclusions.json").write_text(json.dumps(["chrome.exe"]), encoding="utf-8")
    (tmp_path / "games.json").write_text(json.dumps([
        {"id": "x", "name": "Battle.net", "exes": ["C:/B/Battle.net.exe"], "source": "folder"},
        {"id": "y", "name": "Krita", "exes": ["C:/K/krita.exe"], "source": "manual"}]), encoding="utf-8")
    s = Store(tmp_path)
    assert s.is_excluded("photoshop.exe") and s.is_excluded("chrome.exe") and not s.is_excluded("krita.exe")
    assert list(s.games) == ["y"]
    s.remove_exclusion("photoshop.exe")
    assert not Store(tmp_path).is_excluded("photoshop.exe")


def test_launchers_are_not_games(tmp_path):
    from gameboost import scanner
    fake_exe(str(tmp_path / "Battle.net" / "Battle.net.exe"), dlls=(b"d3d11.dll",))
    fake_exe(str(tmp_path / "Cool" / "Cool.exe"), dlls=(b"d3d11.dll",))
    fake_exe(str(tmp_path / "Cool" / "CoolLauncher.exe"), dlls=(b"d3d11.dll",))
    found = scanner.scan_root(str(tmp_path))
    assert [(g.name, [os.path.basename(e) for e in g.exes]) for g in found] == [("Cool", ["Cool.exe"])]

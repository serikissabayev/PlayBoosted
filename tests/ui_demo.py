"""Рендерит окно в PNG с демо-данными (offscreen). Используется и как смоук-тест."""
import os, sys, tempfile
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from PySide6.QtWidgets import QApplication
from gameboost.config import Game, Store, make_id
from gameboost.engine import Engine
from gameboost.gpu import FakeGpuMonitor
from gameboost.power import DryRunPower
from gameboost.procs import ProcInfo
from gameboost.ui.controller import Controller
from gameboost.ui.main_window import MainWindow


def build(tmp, theme="light"):
    from gameboost import i18n
    i18n.set_language("ru")
    app = QApplication.instance() or QApplication([])
    from gameboost.ui import icons as _i
    _i.load_fonts()
    store = Store(tmp)
    store.settings.theme = theme
    demo = [("Starfall Odyssey", "steam", "DirectX 12"), ("Ember Crown", "steam", "Vulkan"),
            ("Iron Meridian", "steam", "DirectX 12"), ("Quiet Orbit", "steam", "DirectX 9"),
            ("Hollow Kingdoms", "gog", "DirectX 11"), ("Torrent Game", "manual", "Unity"), ("Pixel Rally", "epic", "DirectX 12")]
    for n, s, a in demo:
        exe = rf"D:\Games\{n}\{n.split()[0]}.exe"
        store.add_game(Game(id=make_id(exe), name=n, exes=[exe], folder=rf"D:\Games\{n}", source=s, api=a))
    procs = {1: ProcInfo(1, "Starfall.exe", r"D:\Games\Starfall Odyssey\Starfall.exe", 5.0)}
    gpu = FakeGpuMonitor(); gpu.values = {1: 83.0}
    power = DryRunPower()
    eng = Engine(store, power, gpu, lister=lambda: list(procs.values()), state_file=os.path.join(tmp, "st.json"))
    eng.start(); eng.tick()
    ctl = Controller(store, eng)
    win = MainWindow(ctl, power)
    return app, win, ctl, procs, eng


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else "/tmp/claude-0/shots"
    for theme in ("light", "dark"):
        tmp = tempfile.mkdtemp()
        app, win, ctl, procs, eng = build(tmp, theme)
        win.show(); app.processEvents(); win.refresh(); app.processEvents()
        for i, name in enumerate(("home", "games", "mouse", "excl", "settings")):
            win._goto(i); win.stack.setCurrentIndex(i)
            app.processEvents(); win.games._relayout(); app.processEvents()
            win.grab().save(f"{out}/{theme}_{name}.png")
        win.close()
    print("ok")

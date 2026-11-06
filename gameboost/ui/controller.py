"""Связка UI с движком: фоновый поток мониторинга и сканирование игр."""
from __future__ import annotations

import logging
import os
import threading
import time

from PyQt6.QtCore import QObject, QThread, pyqtSignal

from .. import scanner
from ..config import Game, Store, make_id
from ..i18n import tr
from ..engine import Engine
from ..mouse import MouseFilter

log = logging.getLogger("gameboost.ui")


class ScanWorker(QThread):
    progress = pyqtSignal(str)
    done = pyqtSignal(list)

    def __init__(self, fn, parent=None):
        super().__init__(parent)
        self.fn = fn

    def run(self):
        try:
            res = self.fn(self.progress.emit)
        except Exception:  # noqa: BLE001
            log.exception("scan failed")
            res = []
        self.done.emit(res)


class Controller(QObject):
    games_changed = pyqtSignal()
    scan_progress = pyqtSignal(str)
    scan_state = pyqtSignal(bool)          # идёт ли скан
    toast = pyqtSignal(str)

    def __init__(self, store: Store, engine: Engine):
        super().__init__()
        self.store = store
        from ..energy import EnergyMeter
        self.energy = EnergyMeter(store)
        self.engine = engine
        self._stop = threading.Event()
        self._thread = threading.Thread(target=engine.run_loop, args=(self._stop,), daemon=True, name="engine")
        self._worker: ScanWorker | None = None
        self.mouse = MouseFilter(store.settings)

    # --- жизненный цикл ---
    def start(self):
        self._thread.start()
        self.mouse.sync()

    def shutdown(self):
        try:
            self.mouse.stop()
        except Exception:  # noqa: BLE001
            log.exception("mouse stop")
        self._stop.set()
        self._thread.join(timeout=4)
        try:
            self.engine.shutdown()
        except Exception:  # noqa: BLE001
            log.exception("shutdown")

    # --- сканирование ---
    @property
    def scanning(self) -> bool:
        return self._worker is not None and self._worker.isRunning()

    def _run_scan(self, fn, on_done):
        if self.scanning:
            self.toast.emit(tr("Сканирование уже идёт"))
            return
        w = ScanWorker(fn, self)
        w.progress.connect(self.scan_progress)
        w.done.connect(on_done)
        w.finished.connect(lambda: self.scan_state.emit(False))
        self._worker = w
        self.scan_state.emit(True)
        w.start()

    def start_scan(self):
        def finished(found):
            new, upd = self.store.merge_scan(found)
            self.store.settings.last_scan = time.time()
            self.store.save()
            self.games_changed.emit()
            self.toast.emit(tr("Скан завершён: новых игр {new}, обновлено {upd}", new=new, upd=upd))
        self._run_scan(lambda cb: scanner.full_scan(cb), finished)

    def add_folder(self, path: str):
        def finished(found):
            for g in found:
                self.store.add_game(g)
            self.games_changed.emit()
            if found:
                self.toast.emit(tr("Добавлено игр: {n}", n=len(found)))
            else:
                self.toast.emit(tr("В папке нет признаков игры (DirectX/Vulkan/OpenGL/Unity). "
                                   "Добавьте нужный .exe кнопкой «Добавить игру»"))
        self._run_scan(lambda cb: scanner.scan_folder(path, cb), finished)

    def add_exe(self, path: str, name: str | None = None) -> Game:
        g = scanner.game_from_exe(path, name)
        self.store.add_game(g)
        self.games_changed.emit()
        return g

    def remove_game(self, gid: str):
        self.store.remove_game(gid)
        self.games_changed.emit()

    def set_enabled(self, gid: str, on: bool):
        self.store.set_enabled(gid, on)

    def rename(self, gid: str, name: str):
        self.store.rename_game(gid, name)
        self.games_changed.emit()

    def exclude_process(self, proc_name: str):
        self.store.add_exclusion(proc_name)

    # --- кнопки «+» и «−» на главной ---
    def add_running(self, proc_name: str, exe: str, title: str, profile: str = "full") -> Game:
        """Добавить запущенную программу как игру и сразу применить режим."""
        if exe:
            g = scanner.game_from_exe(exe, title)
        else:                              # путь скрыт (античит): сопоставляем по имени процесса
            g = Game(id=make_id(proc_name), name=title, exes=[proc_name], source="manual")
        self.store.add_game(g)
        self.store.set_profile(g.id, profile)
        self.games_changed.emit()
        self.engine.refresh_now()
        return g

    def mark_light(self, proc_name: str, exe: str, title: str) -> bool:
        """«Лёгкая игра»: энергосбережение, но CPU без лимита. True, если игра уже была в списке."""
        existed = bool(self.store.set_profile_by_exe(proc_name, "light"))
        self.store.remove_exclusion(proc_name)
        if not existed:
            self.add_running(proc_name, exe, title, "light")
        self.games_changed.emit()
        self.engine.refresh_now()
        return existed

    def set_profile(self, gid: str, profile: str):
        self.store.set_profile(gid, profile)
        self.games_changed.emit()
        self.engine.refresh_now()

    def ignore_process(self, proc_name: str) -> list[str]:
        """«Не игра»: убрать из списка игр, добавить в исключения, снять режим. Возвращает убранные игры."""
        removed = self.store.remove_games_by_exe_name(proc_name)
        self.store.add_exclusion(proc_name)
        self.engine.drop_name(proc_name)
        self.games_changed.emit()
        self.engine.refresh_now()
        return removed

    def reset_process(self, proc_name: str) -> None:
        """«Вернуть»: отменить выбор пользователя, программа снова определяется автоматически."""
        self.store.remove_exclusion(proc_name)
        self.store.unlist_by_exe_name(proc_name)
        self.engine.drop_name(proc_name)
        self.games_changed.emit()
        self.engine.refresh_now()

    def maybe_autoscan(self):
        """Скан при первом запуске и раз в сутки."""
        if time.time() - self.store.settings.last_scan > 24 * 3600:
            self.start_scan()

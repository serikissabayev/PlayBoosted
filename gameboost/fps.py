"""FPS без внедрения в игру: читаем кадры через Intel PresentMon (MIT, события ETW Windows).
PresentMon.exe кладётся рядом с PlayBoosted.exe (или в папку tools). Без него оверлей покажет остальные данные, а FPS прочерком."""
from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
import time
from collections import deque

log = logging.getLogger("gameboost.fps")
NO_WINDOW = 0x08000000


def find_presentmon() -> str | None:
    here = os.path.dirname(os.path.abspath(sys.executable if getattr(sys, "frozen", False) else sys.argv[0]))
    for d in (here, os.path.join(here, "tools")):
        try:
            for f in sorted(os.listdir(d)):
                if f.lower().startswith("presentmon") and f.lower().endswith(".exe"):
                    return os.path.join(d, f)
        except OSError:
            pass
    return None                                   # в PATH не ищем: там мог бы лежать чужой файл с таким именем


def parse_header(line: str) -> dict[str, int]:
    cols = [c.strip().strip('"') for c in line.strip().split(",")]
    return {c: i for i, c in enumerate(cols)}


def frame_ms(cols: dict[str, int], line: str) -> float | None:
    """Время кадра (мс) из строки CSV PresentMon 1.x (MsBetweenPresents) и 2.x (FrameTime / MsBetweenPresents)."""
    parts = line.strip().split(",")
    for name in ("MsBetweenPresents", "FrameTime", "msBetweenPresents"):
        i = cols.get(name)
        if i is not None and i < len(parts):
            try:
                v = float(parts[i])
                return v if v > 0 else None
            except ValueError:
                return None
    return None


def fps_from_times(times: list[float]) -> float | None:
    if not times:
        return None
    total = sum(times)
    return 1000.0 * len(times) / total if total > 0 else None


def can_trace() -> bool:
    """Пустит ли Windows к счётчику кадров: нужны права администратора или группа «Пользователи журналов
    производительности» (Performance Log Users)."""
    if sys.platform != "win32":
        return True
    try:
        import ctypes
        if ctypes.windll.shell32.IsUserAnAdmin():
            return True
        import win32security
        sid = win32security.ConvertStringSidToSid("S-1-5-32-559")
        return bool(win32security.CheckTokenMembership(None, sid))
    except Exception:  # noqa: BLE001
        return False


class FpsMeter:
    """Следит за кадрами одного процесса. start(pid) / stop(); current() — среднее за последнюю ~1 с.
    PresentMon запускается и читается в своём потоке: окно его не ждёт. У каждого запуска свой список кадров."""
    ARGS = (("--process_id", "{pid}", "--output_stdout", "--stop_existing_session", "--no_console_stats",
             "--terminate_on_proc_exit"),
            ("-process_id", "{pid}", "-output_stdout", "-stop_existing_session", "-no_top"))

    def __init__(self):
        self.exe = find_presentmon()
        self._pid: int | None = None
        self._run: dict | None = None

    @property
    def available(self) -> bool:
        return self.exe is not None

    def start(self, pid: int) -> None:
        if not self.exe or self._pid == pid:
            return
        self.stop()
        self._pid = pid
        run = self._run = {"stop": False, "proc": None, "fps": None, "at": 0.0, "lock": threading.Lock()}
        threading.Thread(target=self._work, args=(run, pid), daemon=True, name="presentmon").start()

    def stop(self) -> None:
        run, self._run, self._pid = self._run, None, None
        if run is None:
            return
        with run["lock"]:
            run["stop"] = True
            p = run["proc"]
        if p is not None and p.poll() is None:
            try:
                p.terminate()
            except Exception:  # noqa: BLE001
                pass

    def _work(self, run: dict, pid: int) -> None:
        for args in self.ARGS:                    # ключи новой версии, потом старой
            try:
                with run["lock"]:
                    if run["stop"]:
                        return
                    run["proc"] = subprocess.Popen(
                        [self.exe] + [a.format(pid=pid) for a in args], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                        stdin=subprocess.DEVNULL, text=True, errors="replace", creationflags=NO_WINDOW if sys.platform == "win32" else 0)
                if self._read(run, run["proc"].stdout):
                    return                        # данные шли: ключи подошли, процесс закончился сам
            except Exception:  # noqa: BLE001
                log.exception("PresentMon")

    @staticmethod
    def _read(run: dict, lines) -> bool:
        cols: dict[str, int] = {}
        frames: deque = deque()                   # (время, мс кадра)
        for line in lines:
            if not cols:
                if "Application" in line or "ProcessName" in line:
                    cols = parse_header(line)
                continue
            ms = frame_ms(cols, line)
            if ms is not None:
                now = time.monotonic()
                frames.append((now, ms))
                while frames and now - frames[0][0] > 1.0:
                    frames.popleft()
                run["fps"], run["at"] = fps_from_times([m for _, m in frames]), now
        return bool(cols)

    def current(self) -> float | None:
        run = self._run
        if run is None or run["fps"] is None or time.monotonic() - run["at"] > 2.0:
            return None                           # кадров нет (пауза, свёрнута)
        return run["fps"]

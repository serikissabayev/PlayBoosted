"""FPS без внедрения в игру: читаем кадры через Intel PresentMon (MIT, события ETW Windows).
PresentMon.exe кладётся рядом с PlayBoosted.exe (или в папку tools). Без него оверлей покажет остальные данные, а FPS прочерком."""
from __future__ import annotations

import logging
import os
import shutil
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
    return shutil.which("PresentMon") or shutil.which("PresentMon.exe")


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


class FpsMeter:
    """Следит за кадрами одного процесса. start(pid) / stop(); fps — среднее за последние ~1 с."""

    def __init__(self):
        self.exe = find_presentmon()
        self.fps: float | None = None
        self._proc: subprocess.Popen | None = None
        self._pid: int | None = None
        self._frames: deque = deque()          # (время, мс кадра)

    @property
    def available(self) -> bool:
        return self.exe is not None

    def start(self, pid: int) -> None:
        if not self.exe or self._pid == pid:
            return
        self.stop()
        self._pid = pid
        for args in (["--process_id", str(pid), "--output_stdout", "--stop_existing_session", "--no_console_stats"],
                     ["-process_id", str(pid), "-output_stdout", "-stop_existing_session", "-no_top"]):
            try:
                self._proc = subprocess.Popen([self.exe] + args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                              text=True, creationflags=NO_WINDOW)
                threading.Thread(target=self._read, args=(self._proc,), daemon=True, name="presentmon").start()
                time.sleep(0.4)
                if self._proc.poll() is None:
                    return                       # ключи этой версии подошли
            except Exception:  # noqa: BLE001
                log.exception("PresentMon")
        self._proc = None

    def stop(self) -> None:
        p, self._proc, self._pid = self._proc, None, None
        self.fps = None
        self._frames.clear()
        if p and p.poll() is None:
            try:
                p.terminate()
            except Exception:  # noqa: BLE001
                pass

    def _read(self, proc) -> None:
        cols: dict[str, int] = {}
        for line in proc.stdout:                  # type: ignore[union-attr]
            if not cols:
                if "Application" in line or "ProcessName" in line:
                    cols = parse_header(line)
                continue
            ms = frame_ms(cols, line)
            if ms is not None:
                now = time.monotonic()
                self._frames.append((now, ms))
                while self._frames and now - self._frames[0][0] > 1.0:
                    self._frames.popleft()
                self.fps = fps_from_times([m for _, m in self._frames])

    def current(self) -> float | None:
        if self._frames and time.monotonic() - self._frames[-1][0] > 2.0:
            return None                           # кадров нет (пауза, свёрнута)
        return self.fps

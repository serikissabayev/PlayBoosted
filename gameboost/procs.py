"""Список процессов."""
from __future__ import annotations

from dataclasses import dataclass

import psutil


@dataclass(frozen=True)
class ProcInfo:
    pid: int
    name: str
    exe: str      # может быть пустым (нет доступа, например у защищённых античитом)
    ctime: float


def list_processes() -> list[ProcInfo]:
    out = []
    for p in psutil.process_iter(["pid", "name", "exe", "create_time"]):
        try:
            info = p.info
            pid = info["pid"]
            if pid in (0, 4):
                continue
            out.append(ProcInfo(pid, info.get("name") or "", info.get("exe") or "",
                                info.get("create_time") or 0.0))
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return out

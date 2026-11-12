"""Список процессов."""
from __future__ import annotations

from dataclasses import dataclass

import sys

import psutil

_LINUX = sys.platform.startswith("linux")


@dataclass(frozen=True)
class ProcInfo:
    pid: int
    name: str
    exe: str      # может быть пустым (нет доступа, например у защищённых античитом)
    ctime: float


def list_processes() -> list[ProcInfo]:
    out = []
    attrs = ["pid", "name", "exe", "create_time"] + (["cmdline"] if _LINUX else [])
    for p in psutil.process_iter(attrs):
        try:
            info = p.info
            pid = info["pid"]
            if pid in (0, 4):
                continue
            exe = info.get("exe") or ""
            name = info.get("name") or ""
            if _LINUX:
                from . import linux
                real = linux.real_exe(exe, info.get("cmdline"))
                if real != exe:                       # игра под Wine/Proton: настоящее имя берём из командной строки
                    exe, name = real, real.rsplit("/", 1)[-1]
            out.append(ProcInfo(pid, name, exe, info.get("create_time") or 0.0))
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return out

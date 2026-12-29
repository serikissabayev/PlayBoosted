"""Полная уборка следов в системе: `PlayBoosted.exe --cleanup`.

Вызывается при удалении (Steam: installscript.vdf, блок Run Process On Uninstall; установщик Inno: UninstallRun).
Снимает автозапуск и задачу планировщика, возвращает прежние режим питания и лимит процессора,
сбрасывает разгон GPU, возвращает кулер в «Авто», удаляет запись имени приложения для уведомлений. Настройки пользователя не трогает.
"""
from __future__ import annotations

import logging
import sys

log = logging.getLogger("gameboost.cleanup")


def run(power=None, oc=None, autostart=None, fan=None, store=None) -> list[str]:
    """Возвращает список выполненных шагов (для журнала и тестов). Каждый шаг независим: сбой одного не мешает остальным."""
    done: list[str] = []
    if autostart is None:
        from . import autostart
    for name, fn in (("autostart", lambda: autostart.set_autostart(False)),
                     ("watchdog", lambda: autostart.set_watchdog(False))):
        try:
            fn()
            done.append(name)
        except Exception:  # noqa: BLE001
            log.exception("cleanup %s", name)
    try:
        if oc is None:
            from .gpuoc import create_oc
            oc = create_oc()
        oc.reset()
        done.append("oc")
    except Exception:  # noqa: BLE001
        log.exception("cleanup oc")
    try:
        from . import fan as fanmod
        f = fan if fan is not None else fanmod.create()
        if f.available:
            f.apply(fanmod.AUTO)
        done.append("fan")
    except Exception:  # noqa: BLE001
        log.exception("cleanup fan")
    try:
        from .ui.elevate import delete_admin_task
        delete_admin_task()
        done.append("admin_task")
    except Exception:  # noqa: BLE001
        log.exception("cleanup admin task")
    try:
        from .config import Store
        from .engine import default_profile
        from .power import create_backend
        st = store if store is not None else Store()
        # программа уже вернула прежнее питание при выходе: трогаем, только если не успела
        if st.settings.orig_saved and (power or create_backend(False)).apply(default_profile(st.settings))[0]:
            st.settings.orig_saved = False
            st.save()
        done.append("power")
    except Exception:  # noqa: BLE001
        log.exception("cleanup power")
    if sys.platform == "win32":
        try:
            import winreg
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, r"Software\Classes\AppUserModelId\PlayBoosted")
            done.append("appid")
        except OSError:
            pass
    return done

"""PlayBoosted: автоматическое переключение питания при запуске игр.

Запуск:  python main.py [--minimized] [--dry-run] [--selftest]
"""
from __future__ import annotations

import argparse
import logging
import os
import sys
import time
from logging.handlers import RotatingFileHandler

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def restore_child_env(env=None, frozen=None, platform=None) -> None:
    """Собранная программа (PyInstaller) подставляет свои библиотеки в LD_LIBRARY_PATH. Сама программа их уже
    загрузила, а вот системные команды, которые она запускает (systemctl, powerprofilesctl, nvidia-smi, xhost),
    с чужими библиотеками ломаются. Возвращаем окружение как было до запуска: на текущий процесс это не влияет."""
    env = os.environ if env is None else env
    frozen = getattr(sys, "frozen", False) if frozen is None else frozen
    platform = sys.platform if platform is None else platform
    if not frozen or not platform.startswith("linux"):
        return
    for var in ("LD_LIBRARY_PATH", "LD_PRELOAD"):
        orig = env.pop(var + "_ORIG", None)
        if orig is not None:
            env[var] = orig
        else:
            env.pop(var, None)


restore_child_env()

from gameboost import safeenv  # noqa: E402

REMOVED_ENV = safeenv.clean()          # до загрузки Qt: чужие папки с библиотеками не подсунуть

from gameboost.config import Store, data_dir  # noqa: E402
from gameboost.engine import Engine  # noqa: E402
from gameboost.gpu import create_monitor  # noqa: E402
from gameboost.power import create_backend  # noqa: E402

from gameboost.session import own_session_id, user_tag  # noqa: E402

# Канал «программа уже запущена» свой у каждого пользователя: на Windows именованные каналы общие для всех сессий,
# на Linux сокет лежит в общей /tmp. С общим именем копии двух учётных записей мешали друг другу.
SOCKET_NAME = f"PlayBoosted-{user_tag()}"


APP_ID = "PlayBoosted"


def _register_app_id():
    """Свой AppUserModelID: иконка на панели задач и имя/иконка в уведомлениях вместо python.exe и длинного ID."""
    try:
        import ctypes
        import winreg
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
        key = winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"Software\Classes\AppUserModelId\{APP_ID}")
        winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ, "PlayBoosted")
        icon = data_dir() / "app_icon.png"
        winreg.SetValueEx(key, "IconUri", 0, winreg.REG_SZ, str(icon))
        winreg.CloseKey(key)
    except Exception:  # noqa: BLE001
        logging.getLogger("gameboost").warning("AppUserModelID не зарегистрирован", exc_info=True)


def _write_app_icon():
    from gameboost.ui import icons
    try:
        icons.app_icon(256).pixmap(256, 256).save(str(data_dir() / "app_icon.png"))
    except Exception:  # noqa: BLE001
        pass


def setup_logging():
    h = RotatingFileHandler(data_dir() / "gameboost.log", maxBytes=1_000_000, backupCount=2, encoding="utf-8")
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(h)

    def hook(t, v, tb):
        logging.getLogger("gameboost").critical("Необработанное исключение", exc_info=(t, v, tb))
    sys.excepthook = hook


def selftest(args) -> int:
    """Проверка без окна: что видит программа на этом компьютере."""
    from gameboost import scanner
    if sys.stdout is None:                  # собранный .exe без консоли: пишем отчёт в файл рядом с настройками
        sys.stdout = open(data_dir() / "selftest.txt", "w", encoding="utf-8")
        sys.stderr = sys.stdout
    print("=== PlayBoosted selftest ===")
    print("Платформа:", sys.platform)
    power = create_backend(args.dry_run)
    print("Питание:", type(power).__name__)
    print(power.diagnostics())
    from gameboost.gpuoc import create_oc
    oc = create_oc()
    print("Разгон GPU:", type(oc).__name__, "|", oc.diagnostics() if hasattr(oc, "diagnostics") else (oc.vendor or "нет карты"))
    if sys.platform == "win32":
        from PySide6.QtWidgets import QApplication, QWidget
        from gameboost.ui import topmost
        _app = QApplication.instance() or QApplication([])
        _w = QWidget()
        _w.resize(50, 20)
        _w.show()
        print("Оверлей поверх всех:", topmost.prepare(_w), "| полноэкранная игра сейчас:", topmost.exclusive_fullscreen())
        _w.close()
    from gameboost import amd, gpuinfo
    print("Видеокарты:", "; ".join(f"{g['vendor']} {g['name']}" for g in gpuinfo.detect()) or "не найдены",
          "| главная:", gpuinfo.label() or "-")
    if sys.platform == "win32" and amd.adl() is not None:
        print("Radeon (ADL):", amd.adl().diagnostics())
    elif amd.linux_card() is not None:
        print("Radeon (amdgpu):", amd.linux_card().diagnostics())
    from gameboost import session as sessmod
    sw = sessmod.SessionWatch()
    print("Сессия:", sessmod.own_session_id(), "| пользователь:", sessmod.user_tag(),
          "| активна:", sw.active(), sw.reason or "", "| состояние:", sw._query())
    from gameboost import fan as fanmod
    fc = fanmod.create()
    print("Кулер:", (fc.backend.kind + " " + fc.name) if fc.available else ("недоступен " + fc.hint).strip(),
          "| уровни:", list(fc.levels), "| через помощника" if fc.via_helper else "")
    gpu = create_monitor()
    print("GPU-монитор:", type(gpu).__name__, "|", gpu.status)
    if gpu.available:
        gpu.sample()
        time.sleep(2)
        top = sorted(gpu.sample().items(), key=lambda x: -x[1])[:8]
        print("Нагрузка 3D по PID:", top or "пусто (GPU простаивает)")
    print("Скан игр…")
    games = scanner.full_scan(lambda t: None)
    for g in sorted(games, key=lambda g: g.name.lower()):
        print(f"  [{g.source:6}] {g.name:40} {g.api:12} exe={len(g.exes)}")
    print(f"Найдено игр: {len(games)}")
    return 0


def _lock_owner_alive(path, wait: float) -> bool:
    """Жива ли копия, оставившая файл блокировки. Qt сам не разбирается с пустым файлом (внезапно пропало питание) и с
    файлом под прежним именем компьютера: такая блокировка навсегда мешала запуску."""
    import psutil
    end = time.monotonic() + wait
    while True:
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except FileNotFoundError:
            return False
        except OSError:
            return True                      # файл держит другая программа
        if len(lines) >= 2 and lines[0].strip().isdigit():
            try:
                name = os.path.splitext(psutil.Process(int(lines[0])).name())[0].lower()
            except psutil.NoSuchProcess:
                return False
            except (psutil.Error, OSError, OverflowError):
                return True
            return name.startswith(("playboosted", "python"))
        if time.monotonic() >= end:          # файл так и пуст: его никто не дописывает
            return False
        time.sleep(0.1)


def take_lock(path=None, wait: float = 1.5):
    """Один экземпляр на пользователя: (блокировка, удалось ли её взять)."""
    from pathlib import Path
    from PySide6.QtCore import QLockFile
    path = Path(path) if path else data_dir() / "gameboost.lock"
    lock = QLockFile(str(path))
    lock.setStaleLockTime(0)
    if lock.tryLock(100):
        return lock, True
    if not _lock_owner_alive(path, wait):
        logging.getLogger("gameboost").warning("Блокировка осталась от прошлого запуска: убираю")
        lock.removeStaleLockFile()
        return lock, lock.tryLock(100)
    return lock, False


def quit_running(timeout: float = 15.0) -> int:
    """Просит запущенную копию выйти штатно (снять разгон, вернуть кулер и питание) и ждёт. 0 = закрыта, 1 = не вышла."""
    from PySide6.QtCore import QCoreApplication
    from PySide6.QtNetwork import QLocalSocket
    _app = QCoreApplication.instance() or QCoreApplication([])
    lock, got = take_lock()
    if got:
        lock.unlock()
        return 0
    sock = QLocalSocket()
    sock.connectToServer(SOCKET_NAME)
    if not sock.waitForConnected(1000):
        return 1
    sock.write(b"quit")
    sock.waitForBytesWritten(1000)
    sock.disconnectFromServer()
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if lock.tryLock(200):
            lock.unlock()
            return 0
        time.sleep(0.2)
    return 1


def _quit_on_signals(app) -> None:
    """Завершение сеанса, kill, Ctrl+C: выходим штатно, чтобы снять разгон и вернуть питание."""
    import signal
    from PySide6.QtCore import QTimer

    def handler(*_):
        QTimer.singleShot(0, app.quit)
    for name in ("SIGTERM", "SIGINT", "SIGHUP"):
        sig = getattr(signal, name, None)
        if sig is not None:
            try:
                signal.signal(sig, handler)
            except (OSError, ValueError):
                pass
    app._sig_timer = QTimer()                # Qt сам не отдаёт управление Python: будим интерпретатор раз в 300 мс
    app._sig_timer.timeout.connect(lambda: None)
    app._sig_timer.start(300)


def _give_back_files() -> None:
    """После работы от root (Linux) возвращаем файлы настроек владельцу папки, иначе обычный запуск их не запишет."""
    if not hasattr(os, "geteuid") or os.geteuid() != 0:
        return
    try:
        d = data_dir()
        st = os.stat(d)
        for f in d.rglob("*"):
            try:
                os.chown(f, st.st_uid, st.st_gid, follow_symlinks=False)   # по ссылке можно было отдать чужой файл
            except OSError:
                pass
    except OSError:
        pass


def _main() -> int:
    if len(sys.argv) > 1 and sys.argv[1] in ("--root-helper", "--root-setup"):   # от root, без окна и без настроек
        from gameboost import roothelper
        return roothelper.main(sys.argv[2:], setup=sys.argv[1] == "--root-setup")
    ap = argparse.ArgumentParser()
    ap.add_argument("--minimized", action="store_true", help="запуск сразу в трей")
    ap.add_argument("--dry-run", action="store_true", help="не менять питание, только имитация")
    ap.add_argument("--no-glass", action="store_true", help="выключить полупрозрачность окна")
    ap.add_argument("--elevated", action="store_true", help="служебный: запуск после повышения прав")
    ap.add_argument("--cleanup", action="store_true", help="убрать автозапуск, вернуть питание и выйти (для удаления программы)")
    ap.add_argument("--autostart-on", action="store_true", help="служебный: установщик включает автозапуск")
    ap.add_argument("--drop-admin-task", action="store_true", help="служебный: убрать задачу запуска с правами")
    ap.add_argument("--quit", action="store_true", help="попросить запущенную программу закрыться и дождаться (для установщика)")
    ap.add_argument("--selftest", action="store_true", help="текстовая проверка без окна")
    args = ap.parse_args()
    setup_logging()
    log = logging.getLogger("gameboost")
    if REMOVED_ENV:
        log.info("Окружение: убраны переменные %s", ", ".join(REMOVED_ENV))

    if args.selftest:
        return selftest(args)
    if args.cleanup:
        from gameboost import cleanup
        try:                                 # удаление из Steam: программа может ещё работать в трее
            quit_running()
        except Exception:  # noqa: BLE001
            log.exception("cleanup quit")
        log.info("cleanup: %s", cleanup.run())
        return 0

    if args.autostart_on:
        from gameboost import autostart
        return 0 if autostart.set_autostart(True) else 1
    if args.drop_admin_task:
        from gameboost.ui import elevate
        elevate.delete_admin_task()
        return 0
    if args.quit:
        return quit_running()
    if args.elevated:
        time.sleep(1.0)
    from PySide6.QtNetwork import QLocalServer, QLocalSocket
    from PySide6.QtWidgets import QApplication

    if sys.platform == "win32":
        _register_app_id()
    app = QApplication(sys.argv)
    app.setApplicationName("PlayBoosted")
    app.setQuitOnLastWindowClosed(False)
    from gameboost.power import mark_session_ending
    try:
        app.commitDataRequest.connect(lambda *_: mark_session_ending())   # sign out / shutdown / restart
    except Exception:  # noqa: BLE001
        pass

    if sys.platform == "win32" and own_session_id() == 0 and not os.environ.get("PLAYBOOSTED_ALLOW_SESSION0"):
        # служебная сессия 0: экрана и пользователя нет (запуск от службы или задачи «без входа»). Тут делать нечего
        logging.getLogger("gameboost").warning("Запуск в сессии 0 (без рабочего стола): выхожу")
        return 0

    # один экземпляр: второй запуск лишь показывает окно первого
    lock, got = take_lock()
    if not got and args.elevated:        # просим старую копию выйти и ждём освобождения блокировки до 20 с
        sock = QLocalSocket()
        sock.connectToServer(SOCKET_NAME)
        if sock.waitForConnected(1000):
            sock.write(b"quit")
            sock.waitForBytesWritten(1000)
            sock.disconnectFromServer()
        for _ in range(40):
            time.sleep(0.5)
            if lock.tryLock(100):
                got = True
                break
    if not got:
        sock = QLocalSocket()
        sock.connectToServer(SOCKET_NAME)
        if sock.waitForConnected(500):
            sock.write(b"show")
            sock.waitForBytesWritten(500)
        return 0
    if sys.platform == "win32" and not args.elevated and not args.dry_run:
        # права уже давали раньше: тихо перезапускаемся с ними через задачу планировщика, без окна UAC
        from gameboost.ui import elevate
        if not elevate.is_admin() and elevate.admin_task_ok():
            lock.unlock()
            if elevate.run_admin_task(minimized=args.minimized):
                return 0
            got = lock.tryLock(100)
            if not got:
                return 0
    if args.elevated and sys.platform == "win32":
        from gameboost.ui import elevate
        if elevate.take_minimized_flag():
            args.minimized = True

    from gameboost.ui import icons
    from gameboost.ui.controller import Controller
    from gameboost.ui.main_window import MainWindow

    icons.load_fonts()
    app.setWindowIcon(icons.app_icon())
    _write_app_icon()
    store = Store()
    from gameboost.i18n import set_language, tr
    set_language(store.settings.language)
    if args.no_glass:
        store.settings.backdrop = "off"
        store.save()
    from gameboost.ui.fasttip import InstantTips
    tips = InstantTips(app, enabled=lambda: store.settings.tooltips, dark=lambda: store.settings.theme == "dark")
    app.installEventFilter(tips)
    power = create_backend(args.dry_run)
    gpu = create_monitor()
    from gameboost.gpuoc import create_oc
    from gameboost import fan as fanmod, gpuinfo
    oc = create_oc()
    engine = Engine(store, power, gpu, oc=oc, fan=fanmod.create())
    logging.getLogger("gameboost").info(
        "Видеокарта: %s | все: %s | разгон: %s", gpuinfo.label() or "-",
        "; ".join(f"{g['vendor']} {g['name']}" for g in gpuinfo.detect()) or "-",
        oc.diagnostics() if hasattr(oc, "diagnostics") else type(oc).__name__)
    ctl = Controller(store, engine)
    win = MainWindow(ctl, power)

    QLocalServer.removeServer(SOCKET_NAME)
    server = QLocalServer()
    if sys.platform == "win32":          # копия с правами администратора должна слышать обычную (показать окно, выйти)
        server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
    server.listen(SOCKET_NAME)

    def on_conn():
        c = server.nextPendingConnection()
        if c:
            def on_data(c=c):
                if bytes(c.readAll()).startswith(b"quit"):
                    win.quit_app()
                else:
                    win.show_window()
            c.readyRead.connect(on_data)
    server.newConnection.connect(on_conn)

    ctl.start()
    app.aboutToQuit.connect(ctl.shutdown)
    if args.dry_run:
        engine._log(tr("ТЕСТОВЫЙ РЕЖИМ (--dry-run): питание не меняется"))

    if not (args.minimized and win.tray is not None):
        win.show()
    from PySide6.QtCore import QTimer
    QTimer.singleShot(1500, ctl.maybe_autoscan)
    if sys.platform == "win32":           # копия с правами: дальше запускаться с ними без окна UAC
        from gameboost.ui import elevate
        QTimer.singleShot(3000, elevate.ensure_admin_task)
        if store.settings.watchdog and store.settings.tasks_ver < 1:      # старая задача не работала от батареи
            from gameboost import autostart
            store.settings.tasks_ver = 1
            store.save()
            QTimer.singleShot(4000, lambda: autostart.set_watchdog(True))
    from gameboost.config import APP_VERSION
    log.info("PlayBoosted %s запущен", APP_VERSION)
    _quit_on_signals(app)
    code = app.exec()
    lock.unlock()
    _give_back_files()
    return code


def main() -> int:
    """Любой сбой при старте показываем окном и пишем в файл, чтобы не было «мигнуло и пропало»."""
    try:
        return _main()
    except SystemExit:
        raise
    except BaseException:  # noqa: BLE001
        import traceback
        tb = traceback.format_exc()
        path = ""
        try:
            path = str(data_dir() / "startup_error.txt")
            with open(path, "w", encoding="utf-8") as f:
                f.write(tb)
        except Exception:  # noqa: BLE001
            pass
        print(tb, file=sys.stderr)
        if sys.platform == "win32":
            try:
                import ctypes
                ctypes.windll.user32.MessageBoxW(
                    0, f"PlayBoosted failed to start / PlayBoosted не смог запуститься.\n\n{tb[-1500:]}\n\n{path}",
                    "PlayBoosted: startup error", 0x10)
            except Exception:  # noqa: BLE001
                pass
        return 1


if __name__ == "__main__":
    sys.exit(main())

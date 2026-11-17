import sys
import time

import pytest

from gameboost.config import Settings
from gameboost.mouse import Debouncer, FakeBackend, MouseFilter


def run(deb, seq, thr=50, apply=True, btn="left"):
    """seq: список (down?, t). Возвращает список «пропущено?» для каждого события."""
    return [not deb.feed(btn, d, t, thr, apply)[0] for d, t in seq]


def test_single_click_passes():
    assert run(Debouncer(), [(True, 0), (False, 90)]) == [True, True]


def test_press_bounce_is_blocked():
    # down, up, down(дребезг через 12 мс), up(дребезг): приложение должно увидеть один клик
    assert run(Debouncer(), [(True, 0), (False, 70), (True, 82), (False, 140)]) == [True, True, False, False]


def test_double_click_bounce_between_downs():
    d = Debouncer()
    assert run(d, [(True, 0), (False, 5), (True, 20), (False, 25)]) == [True, True, False, False]


def test_real_double_click_not_blocked():
    # человек: интервал между кликами ~120 мс
    assert run(Debouncer(), [(True, 0), (False, 60), (True, 130), (False, 190)]) == [True] * 4


def test_threshold_zero_disables():
    assert run(Debouncer(), [(True, 0), (False, 5), (True, 8), (False, 12)], thr=0) == [True] * 4


def test_release_bounce_blocked_and_no_stuck_button():
    # реальный клик, отпускание, затем дребезг при отпускании
    r = run(Debouncer(), [(True, 0), (False, 100), (True, 108), (False, 115)])
    assert r == [True, True, False, False]
    # приложение получило ровно down, up


def test_always_alternating_for_app():
    """Что бы ни пришло, приложение видит чередование down/up, без висящей кнопки."""
    import random
    rnd = random.Random(1)
    for _ in range(200):
        d = Debouncer()
        t, down, seen = 0, True, []
        for _ in range(40):
            t += rnd.choice([1, 3, 8, 20, 49, 51, 90, 300])
            passed = not d.feed("left", down, t, 50)[0]
            if passed:
                seen.append(down)
            down = not down
        for a, b in zip(seen, seen[1:]):
            assert a != b, "два одинаковых события подряд"
        if seen:
            assert seen[0] is True


def test_buttons_independent():
    d = Debouncer()
    assert not d.feed("left", True, 0, 50)[0]
    assert not d.feed("right", True, 10, 50)[0]       # другая кнопка, не дребезг


def test_timer_wraparound():
    d = Debouncer()
    assert not d.feed("left", True, 0xFFFFFFF0, 50)[0]
    assert d.feed("left", False, 0xFFFFFFF5, 50)[0] is False
    assert d.feed("left", True, 3, 50)[0] is True     # через границу 32 бит: 19 мс, дребезг


def test_monitor_without_filter_only_reports():
    d = Debouncer()
    blk, iv = d.feed("left", True, 0, 50, apply=False)
    blk2, iv2 = d.feed("left", True, 15, 50, apply=False)
    assert (blk, blk2, iv, iv2) == (False, False, None, 15)


def make(**kw):
    s = Settings(**kw)
    be = FakeBackend()
    return s, MouseFilter(s, be), be


def test_filter_counts_and_saves_stats():
    s, f, be = make(mouse_enabled=True, mouse_left_ms=50)
    assert f.on_event("left", True, 0) is False
    assert f.on_event("left", False, 70) is False
    assert f.on_event("left", True, 80) is True       # дребезг
    assert f.on_event("left", False, 90) is True
    assert s.mouse_blocked_total == 1 and f.blocked_today() == 1 and f.dirty
    assert f.events[-1].blocked and f.events[-1].interval == 80


def test_disabled_filter_never_blocks():
    s, f, be = make(mouse_enabled=False)
    assert [f.on_event("left", d, t) for d, t in [(True, 0), (False, 5), (True, 9), (False, 12)]] == [False] * 4


def test_pause_in_game():
    s, f, be = make(mouse_enabled=True)
    f.paused = True
    f.on_event("left", True, 0); f.on_event("left", False, 5)
    assert f.on_event("left", True, 9) is False


def test_injected_events_pass_untouched():
    s, f, be = make(mouse_enabled=True)
    f.on_event("left", True, 0)
    assert f.on_event("left", True, 3, injected=True) is False


def test_pause_mid_press_does_not_leave_stuck_button():
    s, f, be = make(mouse_enabled=True)
    f.on_event("left", True, 0); f.on_event("left", False, 70)
    assert f.on_event("left", True, 80) is True       # заглушили нажатие
    f.paused = True                                    # включилась игра между down и up
    assert f.on_event("left", False, 90) is True       # парный up всё равно глушим


def test_monitor_records_intervals_and_min():
    s, f, be = make(mouse_enabled=False)
    f.monitor = True
    f.sync()
    assert be.started == 1
    for t in (0, 200, 214, 600):
        f.on_event("left", True, t); f.on_event("left", False, t + 5)
    assert [e.interval for e in f.events] == [None, 200, 14, 386]
    assert f.min_interval == 14
    f.clear_events()
    assert not f.events and f.min_interval is None


def test_sync_starts_and_stops_hook():
    s, f, be = make(mouse_enabled=True)
    f.sync(); assert be.started == 1 and f.running
    f.sync(); assert be.started == 1                  # повторно не ставит
    s.mouse_enabled = False
    f.sync(); assert be.stopped == 1 and not f.running


def test_hook_failure_reported():
    s = Settings(mouse_enabled=True)
    f = MouseFilter(s, FakeBackend(ok=False))
    f.sync()
    assert not f.running and "не удалось" in f.status


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="только Linux")
def test_null_backend_on_linux_says_windows_only():
    s = Settings(mouse_enabled=True)
    f = MouseFilter(s)
    f.sync()
    assert not f.running and "Windows" in f.status


def test_hook_struct_layout_matches_winapi():
    """На 64-битной Windows MSLLHOOKSTRUCT = 32 байта, MSG = 48. flags по смещению 12, time по 16."""
    import ctypes
    from gameboost.mouse import make_structs
    POINT, MSLL, MSG = make_structs()
    assert ctypes.sizeof(POINT) == 8
    if ctypes.sizeof(ctypes.c_void_p) == 8:
        assert ctypes.sizeof(MSLL) == 32 and MSLL.time.offset == 16 and MSLL.flags.offset == 12
        assert ctypes.sizeof(MSG) == 48
    # распаковка из сырого буфера, как делает хук
    buf = (ctypes.c_char * ctypes.sizeof(MSLL))()
    m = MSLL.from_buffer(buf)
    m.time, m.flags = 123456, 1
    got = ctypes.cast(ctypes.addressof(buf), ctypes.POINTER(MSLL)).contents
    assert got.time == 123456 and bool(got.flags & 1)


def test_win_hook_proc_logic_with_fake_user32(monkeypatch):
    """Прогоняем колбэк хука целиком на подменённой user32: проглатывает дребезг, пропускает остальное."""
    import ctypes, sys, types
    from gameboost import mouse as mm
    captured = {}

    class Fn:
        def __init__(self, ret=0): self.ret, self.argtypes, self.restype, self.calls = ret, None, None, []
        def __call__(self, *a): self.calls.append(a); return self.ret

    user32, kernel32 = types.SimpleNamespace(), types.SimpleNamespace()
    user32.SetWindowsHookExW = lambda code, proc, hmod, tid: captured.setdefault("proc", proc) and 1
    user32.CallNextHookEx = Fn(777)
    user32.UnhookWindowsHookEx = Fn()
    user32.GetMessageW = lambda *a: 0               # сразу «WM_QUIT»
    kernel32.GetModuleHandleW = lambda n: 1
    kernel32.GetCurrentThreadId = lambda: 5
    for f in (user32.SetWindowsHookExW, user32.CallNextHookEx, user32.GetMessageW, user32.UnhookWindowsHookEx,
              kernel32.GetModuleHandleW, kernel32.GetCurrentThreadId):
        pass
    # атрибуты argtypes/restype нужны объекту, функции-лямбды их принимают как обычные атрибуты не умеют,
    # поэтому оборачиваем
    class W:
        def __init__(self, f): self.f = f; self.argtypes = None; self.restype = None
        def __call__(self, *a): return self.f(*a)
    for ns in (user32, kernel32):
        for k, v in list(vars(ns).items()):
            if not isinstance(v, Fn):
                setattr(ns, k, W(v))
    monkeypatch.setattr(ctypes, "WinDLL", lambda name, use_last_error=False: user32 if "user32" in name else kernel32,
                        raising=False)
    monkeypatch.setattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE, raising=False)
    monkeypatch.setattr(ctypes, "get_last_error", lambda: 0, raising=False)

    s = Settings(mouse_enabled=True, mouse_left_ms=50)
    f = MouseFilter(s, mm.WinHookBackend())
    f.sync()
    assert f.running, f.status
    proc = captured["proc"]
    _, MSLL, _ = mm.make_structs()

    def send(msg, t, flags=0):
        info = MSLL(); info.time = t; info.flags = flags
        return proc(0, msg, ctypes.addressof(info))

    assert send(0x201, 0) == 777                    # down: пропущено дальше по цепочке
    assert send(0x202, 70) == 777                   # up
    assert send(0x201, 80) == 1                     # дребезг: проглочено
    assert send(0x202, 90) == 1
    assert send(0x201, 5000, flags=1) == 777        # синтетическое событие
    assert send(0x20B, 5010) == 777                 # боковая кнопка: не наша
    assert proc(-1, 0x201, 0) == 777                # nCode < 0: просто передаём дальше
    f.stop()

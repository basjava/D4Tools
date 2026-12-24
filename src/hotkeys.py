"""Global hotkeys via Win32 RegisterHotKey (thread message pump).

No third-party keyboard hooks: keys are claimed with RegisterHotKey so the game
does not also receive them while the chord is registered.
"""
from __future__ import annotations

import logging
import sys
import threading
import time
from typing import Callable

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

# Tk KeyPress.state bits on Windows. 0x8 is NumLock, not Alt.
TK_STATE_SHIFT = 0x0001
TK_STATE_CONTROL = 0x0004
TK_STATE_ALT = 0x20000
TK_STATE_WIN = 0x40000

WM_HOTKEY = 0x0312
WM_QUIT = 0x0012

FKEY_FIRST = 1
FKEY_LAST = 12
VK_F1 = 0x70
VK_F12 = VK_F1 + (FKEY_LAST - FKEY_FIRST)

# Virtual-key codes used by our default chords (letters / digits / F-keys).
# Letter VKs are uppercase A–Z even when the chord string is lower-cased.
_VK_BY_NAME = {
    **{chr(code): code for code in range(ord("0"), ord("9") + 1)},
    **{chr(code): ord(chr(code).upper()) for code in range(ord("a"), ord("z") + 1)},
    **{f"f{n}": VK_F1 + (n - FKEY_FIRST) for n in range(FKEY_FIRST, FKEY_LAST + 1)},
}

_MOD_BY_NAME = {
    "ctrl": MOD_CONTROL,
    "control": MOD_CONTROL,
    "alt": MOD_ALT,
    "shift": MOD_SHIFT,
    "win": MOD_WIN,
    "windows": MOD_WIN,
}

DEFAULT_BINDINGS = {
    "toggle_overlay": "ctrl+shift+h",
    "toggle_map": "ctrl+shift+m",
}


def normalize_hotkey(spec: str) -> str:
    """Canonicalize a chord string (lower-case, sorted modifiers, stable key)."""
    mods, vk_name = _split_spec(spec)
    ordered = []
    for name, flag in (("ctrl", MOD_CONTROL), ("alt", MOD_ALT), ("shift", MOD_SHIFT), ("win", MOD_WIN)):
        if mods & flag:
            ordered.append(name)
    ordered.append(vk_name)
    return "+".join(ordered)


def parse_hotkey(spec: str) -> tuple[int, int]:
    """Parse ``ctrl+shift+h`` into ``(modifiers, virtual_key)``."""
    mods, vk_name = _split_spec(spec)
    return mods | MOD_NOREPEAT, _VK_BY_NAME[vk_name]


def format_hotkey_label(spec: str) -> str:
    """Human-readable chord for UI hints, e.g. ``Ctrl+Shift+H``."""
    mods, vk_name = _split_spec(spec)
    parts = []
    if mods & MOD_CONTROL:
        parts.append("Ctrl")
    if mods & MOD_ALT:
        parts.append("Alt")
    if mods & MOD_SHIFT:
        parts.append("Shift")
    if mods & MOD_WIN:
        parts.append("Win")
    parts.append(vk_name.upper())
    return "+".join(parts)


def first_hotkey_conflict(bindings: dict[str, str], *, ignore: str | None = None) -> tuple[str, str] | None:
    """Return ``(name_a, name_b)`` for the first duplicate chord, else ``None``."""
    seen: dict[str, str] = {}
    for name, spec in bindings.items():
        if ignore is not None and name == ignore:
            continue
        try:
            chord = normalize_hotkey(spec)
        except ValueError:
            continue
        if chord in seen:
            return seen[chord], name
        seen[chord] = name
    return None


def resolve_hotkey_conflicts(
    bindings: dict[str, str],
    defaults: dict[str, str] | None = None,
) -> bool:
    """Repair duplicate chords without resetting unrelated custom bindings.

    Prefer restoring one colliding action to its default when that clears every
    duplicate. Otherwise reset only the names in the current conflict set.
    Returns True when ``bindings`` was mutated.
    """
    defaults = defaults or DEFAULT_BINDINGS
    changed = False
    for _ in range(len(bindings) + 1):
        conflict = first_hotkey_conflict(bindings)
        if conflict is None:
            return changed
        for name in conflict:
            candidate = defaults.get(name)
            if candidate is None:
                continue
            proposed = dict(bindings)
            proposed[name] = candidate
            if first_hotkey_conflict(proposed) is None:
                if bindings.get(name) != candidate:
                    bindings[name] = candidate
                    changed = True
                return changed
        for name in conflict:
            candidate = defaults.get(name)
            if candidate is None or bindings.get(name) == candidate:
                continue
            bindings[name] = candidate
            changed = True
    return changed


_MODIFIER_KEYSYMS = {
    "shift_l", "shift_r", "control_l", "control_r",
    "alt_l", "alt_r", "meta_l", "meta_r",
    "super_l", "super_r", "win_l", "win_r",
}


def hotkey_from_tk_event(event) -> str | None:
    """Convert a Tk ``KeyPress`` into a normalized chord, or ``None`` if incomplete.

    Raises ``ValueError`` when the key is unsupported, or when a letter/digit lacks a modifier.
    """
    keysym = str(getattr(event, "keysym", "") or "").lower()
    if not keysym or keysym in _MODIFIER_KEYSYMS or keysym == "escape":
        return None
    if keysym.startswith("f") and keysym[1:].isdigit() and keysym in _VK_BY_NAME:
        vk_name = keysym
    elif len(keysym) == 1 and keysym in _VK_BY_NAME:
        vk_name = keysym
    elif keysym in _VK_BY_NAME:
        vk_name = keysym
    else:
        raise ValueError(f"unsupported key: {keysym}")

    state = int(getattr(event, "state", 0) or 0)
    mods = 0
    if state & TK_STATE_CONTROL:
        mods |= MOD_CONTROL
    if state & TK_STATE_SHIFT:
        mods |= MOD_SHIFT
    if state & TK_STATE_ALT:
        mods |= MOD_ALT
    if state & TK_STATE_WIN:
        mods |= MOD_WIN
    _require_modifier_unless_function_key(mods, vk_name)

    ordered = []
    for name, flag in (("ctrl", MOD_CONTROL), ("alt", MOD_ALT), ("shift", MOD_SHIFT), ("win", MOD_WIN)):
        if mods & flag:
            ordered.append(name)
    ordered.append(vk_name)
    return "+".join(ordered)


def _split_spec(spec: str) -> tuple[int, str]:
    if not isinstance(spec, str) or not spec.strip():
        raise ValueError("empty hotkey")
    tokens = [part.strip().lower() for part in spec.replace("-", "+").split("+") if part.strip()]
    if not tokens:
        raise ValueError("empty hotkey")
    vk_name = tokens[-1]
    if vk_name not in _VK_BY_NAME:
        raise ValueError(f"unsupported key: {vk_name}")
    mods = 0
    for token in tokens[:-1]:
        flag = _MOD_BY_NAME.get(token)
        if flag is None:
            raise ValueError(f"unsupported modifier: {token}")
        mods |= flag
    _require_modifier_unless_function_key(mods, vk_name)
    return mods, vk_name


def _is_function_key(vk_name: str) -> bool:
    """Return True for supported F-keys such as ``f1`` … ``f12``."""
    return vk_name.startswith("f") and vk_name[1:].isdigit() and vk_name in _VK_BY_NAME


def _require_modifier_unless_function_key(mods: int, vk_name: str) -> None:
    """Letters and digits need a modifier; F-keys may stand alone."""
    if mods == 0 and not _is_function_key(vk_name):
        raise ValueError("hotkey needs at least one modifier")


class HotkeyService:
    """Register system-wide chords and marshal callbacks onto a chosen thread."""

    def __init__(self):
        self._lock = threading.Lock()
        self._bindings: dict[int, tuple[int, int, Callable[[], None], str]] = {}
        self._thread: threading.Thread | None = None
        self._thread_id: int | None = None
        self._ready = threading.Event()
        self._shutdown = threading.Event()
        self._failed: list[str] = []

    @property
    def failed(self) -> list[str]:
        return list(self._failed)

    def bind(self, hotkey_id: int, spec: str, callback: Callable[[], None], name: str) -> None:
        mods, vk = parse_hotkey(spec)
        with self._lock:
            self._bindings[hotkey_id] = (mods, vk, callback, name)

    def start(self) -> bool:
        """Start the listener thread. Returns False when not on Windows or start fails."""
        if sys.platform != "win32":
            logging.info("Hotkeys skipped: RegisterHotKey is Windows-only")
            return False
        self.stop()
        with self._lock:
            self._ready.clear()
            self._shutdown.clear()
            self._failed = []
            self._thread = threading.Thread(target=self._run, name="d4tools-hotkeys", daemon=True)
            self._thread.start()
        if not self._ready.wait(timeout=3.0):
            logging.warning("Hotkey thread failed to become ready")
            self.stop()
            return False
        if self._shutdown.is_set():
            # Timed-out stop won the race; treat as failed start.
            return False
        return True

    def stop(self) -> None:
        self._shutdown.set()
        thread = self._thread
        # Wait briefly so a just-started thread publishes its id before we signal quit.
        deadline = time.monotonic() + 0.5
        while thread is not None and self._thread_id is None and time.monotonic() < deadline:
            time.sleep(0.01)
        thread_id = self._thread_id
        self._thread = None
        self._thread_id = None
        if thread_id is not None and sys.platform == "win32":
            try:
                from ctypes import wintypes
                import ctypes as ct

                user32 = ct.WinDLL("user32", use_last_error=True)
                user32.PostThreadMessageW(wintypes.DWORD(thread_id), WM_QUIT, 0, 0)
            except Exception:
                logging.warning("Could not signal hotkey thread to quit", exc_info=True)
        if thread is not None:
            thread.join(timeout=2.0)
        self._failed = []

    def _run(self) -> None:
        import ctypes as ct
        from ctypes import wintypes

        user32 = ct.WinDLL("user32", use_last_error=True)
        kernel32 = ct.WinDLL("kernel32", use_last_error=True)
        user32.RegisterHotKey.argtypes = [wintypes.HWND, ct.c_int, wintypes.UINT, wintypes.UINT]
        user32.RegisterHotKey.restype = wintypes.BOOL
        user32.UnregisterHotKey.argtypes = [wintypes.HWND, ct.c_int]
        user32.UnregisterHotKey.restype = wintypes.BOOL
        user32.GetMessageW.argtypes = [ct.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
        user32.GetMessageW.restype = ct.c_int
        user32.TranslateMessage.argtypes = [ct.POINTER(wintypes.MSG)]
        user32.TranslateMessage.restype = wintypes.BOOL
        user32.DispatchMessageW.argtypes = [ct.POINTER(wintypes.MSG)]
        user32.DispatchMessageW.restype = ct.c_long

        self._thread_id = int(kernel32.GetCurrentThreadId())
        registered: list[int] = []
        with self._lock:
            items = list(self._bindings.items())
        try:
            for hotkey_id, (mods, vk, _cb, name) in items:
                if self._shutdown.is_set():
                    break
                if user32.RegisterHotKey(None, hotkey_id, mods, vk):
                    registered.append(hotkey_id)
                else:
                    err = ct.get_last_error()
                    self._failed.append(name)
                    logging.warning("RegisterHotKey failed for %s (err=%s)", name, err)
            if self._shutdown.is_set():
                return
            self._ready.set()

            msg = wintypes.MSG()
            while True:
                result = user32.GetMessageW(ct.byref(msg), None, 0, 0)
                if result == 0 or result == -1:
                    break
                if msg.message == WM_HOTKEY:
                    hotkey_id = int(msg.wParam)
                    with self._lock:
                        binding = self._bindings.get(hotkey_id)
                    if binding is not None:
                        _mods, _vk, callback, name = binding
                        try:
                            callback()
                        except Exception:
                            logging.exception("Hotkey callback failed: %s", name)
                    continue
                user32.TranslateMessage(ct.byref(msg))
                user32.DispatchMessageW(ct.byref(msg))
        finally:
            for hotkey_id in registered:
                user32.UnregisterHotKey(None, hotkey_id)
            self._ready.set()

"""Global shortcuts for Windows. Only physical input can invoke a command."""

from __future__ import annotations

import ctypes
from dataclasses import dataclass
import sys
import threading
import time
from typing import Callable


# Match virtual keys instead of translated characters. Ctrl+1 remains Ctrl+1
# regardless of the active input method. Mouse XBUTTON1/2 have their own VKs.
_KEYS = {
    0x05: "Mouse4", 0x06: "Mouse5", 0x08: "Backspace", 0x09: "Tab",
    0x0D: "Enter", 0x13: "Pause", 0x14: "CapsLock", 0x1B: "Esc",
    0x20: "Space", 0x21: "PageUp", 0x22: "PageDown", 0x23: "End",
    0x24: "Home", 0x25: "Left", 0x26: "Up", 0x27: "Right", 0x28: "Down",
    0x2C: "PrintScreen", 0x2D: "Insert", 0x2E: "Delete", 0x5D: "Menu",
    0x90: "NumLock", 0x91: "ScrollLock",
    **{ord(c): c for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"},
    **{0x60 + n: f"Num{n}" for n in range(10)},
    **{0x70 + n: f"F{n + 1}" for n in range(24)},
}
_VK = {name: vk for vk, name in _KEYS.items()}
_NAMES = {name.lower(): name for name in _VK}
_MODIFIERS = {
    0x11: "Ctrl", 0xA2: "Ctrl", 0xA3: "Ctrl",
    0x12: "Alt", 0xA4: "Alt", 0xA5: "Alt",
    0x10: "Shift", 0xA0: "Shift", 0xA1: "Shift",
    0x5B: "Win", 0x5C: "Win",
}
_MOD_FLAGS = {"Ctrl": 0x02, "Alt": 0x01, "Shift": 0x04}
_STANDALONE = {
    "Mouse4", "Mouse5", "Pause", "CapsLock", "ScrollLock",
    "PrintScreen", "Insert", "NumLock", *(f"F{n}" for n in range(1, 25)),
}


def _chord(modifiers: set[str], key: str) -> str:
    return "+".join([m for m in _MOD_FLAGS if m in modifiers] + [key])


def normalize_hotkey(value: str) -> str:
    """Return a canonical shortcut or the empty string for an unbound slot."""
    if not isinstance(value, str):
        raise ValueError("热键必须是字符串。")
    if not value.strip():
        return ""
    *prefix, key = (part.strip() for part in value.split("+"))
    modifiers: set[str] = set()
    for token in prefix:
        modifier = token.capitalize()
        if modifier == "Control":
            modifier = "Ctrl"
        if modifier not in _MOD_FLAGS or modifier in modifiers:
            raise ValueError("热键需由不重复的 Ctrl、Alt、Shift 和一个主键组成。")
        modifiers.add(modifier)
    name = _NAMES.get(key.lower().replace("_", "").replace(" ", ""))
    if not name or name == "Esc":
        raise ValueError("主键不支持或缺失。Esc 用于取消录入。")
    if name not in _STANDALONE and modifiers.isdisjoint({"Ctrl", "Alt"}):
        raise ValueError(f"请为 {name} 添加 Ctrl 或 Alt，以免影响日常输入。")
    return _chord(modifiers, name)


def probe_hotkey(hotkey: str) -> str | None:
    """Check current system registrations, not private in-app shortcuts.

    The registration is deliberately temporary. Permanently registering the
    shortcut would break shared mode and also react to simulated keystrokes.
    """
    hotkey = normalize_hotkey(hotkey)
    if not hotkey:
        return None
    *modifiers, key = hotkey.split("+")
    if key in {"Mouse4", "Mouse5"}:
        return None
    if key == "F12":
        return "Windows 为调试器保留 F12，建议改用 Pause 或其他键。"
    if hotkey in {"Alt+Tab", "Alt+F4", "Ctrl+Alt+Delete"}:
        return f"{hotkey} 是常用系统快捷键，建议更换。"
    if sys.platform != "win32":
        return "仅 Windows 支持系统热键检测。"
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    modifiers_mask = sum(_MOD_FLAGS[m] for m in modifiers)
    # App-defined ID, scoped to this thread since the window handle is NULL.
    probe_id = 0x4D48
    if not user32.RegisterHotKey(None, probe_id, modifiers_mask, _VK[key]):
        error = ctypes.get_last_error()
        if error == 1409:  # ERROR_HOTKEY_ALREADY_REGISTERED
            return f"{hotkey} 已被其他程序或系统注册。"
        return f"Windows 无法注册 {hotkey}（错误 {error}）。"
    if not user32.UnregisterHotKey(None, probe_id):
        return f"Windows 未能注销测试热键 {hotkey}（错误 {ctypes.get_last_error()}）。"
    return None


@dataclass(frozen=True)
class _Press:
    suppress: bool
    command: str | None
    expires: float


def _hook_installed(listener) -> bool:
    # pynput 1.8 sets its ready flag *before* SetWindowsHookEx and does not
    # raise when that call returns NULL. Check the Win32 backend's handle.
    from pynput._util.win32 import SystemHook

    hook = SystemHook._HOOKS.get(listener.ident)
    return bool(hook and hook._hook)


class HotkeyManager:
    """Dispatch from pynput's hook threads. Both callbacks should only enqueue."""

    def __init__(
        self,
        on_trigger: Callable[[str], None],
        on_capture: Callable[[str | None], None],
    ) -> None:
        self._on_trigger = on_trigger
        self._on_capture = on_capture
        self.on_release: Callable[[str], None] | None = None
        self._lock = threading.Lock()
        self._bindings: dict[str, str] = {}
        self._primaries: set[str] = set()
        self._panic = ""
        self._exclusive = False
        self._capturing = False
        self._modifiers: set[int] = set()
        self._down: dict[str, _Press] = {}
        self._keyboard = None
        self._mouse = None

    def update(self, bindings: dict[str, str], exclusive: bool) -> None:
        """Atomically replace the command map, retaining pending key-up pairs."""
        mapping: dict[str, str] = {}
        panic = ""
        for command, value in bindings.items():
            key = normalize_hotkey(value)
            if not key:
                continue
            if key in mapping:
                raise ValueError(f"热键 {key} 重复。")
            mapping[key] = command
            if command == "panic" and "+" not in key:
                panic = key
        primaries = {key.split("+")[-1] for key in mapping}
        if panic and any(key.endswith("+" + panic) for key in mapping):
            raise ValueError(f"单键急停 {panic} 不能用作其他热键的主键。")
        with self._lock:
            self._bindings = mapping
            self._primaries = primaries
            self._panic = panic
            self._exclusive = exclusive

    def start(self) -> None:
        if self.is_alive():
            return
        if self._keyboard is not None:
            self.stop()
        if sys.platform != "win32":
            raise RuntimeError("全局热键仅支持 Windows。")
        from pynput import keyboard, mouse

        try:
            self._keyboard = keyboard.Listener(win32_event_filter=self._keyboard_filter)
            self._mouse = mouse.Listener(win32_event_filter=self._mouse_filter)
            listeners = (self._keyboard, self._mouse)
            for listener in listeners:
                listener.start()
            deadline = time.monotonic() + 1.5
            while not self.is_alive():
                if not all(t.is_alive() for t in listeners) or time.monotonic() >= deadline:
                    raise RuntimeError("Windows 键盘或鼠标热键监听未能启动。")
                time.sleep(0.01)
        except Exception:
            self.stop()
            raise

    def is_alive(self) -> bool:
        return all(
            t is not None and t.is_alive() and t.running and _hook_installed(t)
            for t in (self._keyboard, self._mouse)
        )

    def stop(self) -> None:
        listeners = [item for item in (self._keyboard, self._mouse) if item and item.is_alive()]
        try:
            for listener in listeners:
                loop = getattr(listener, "_message_loop", None)
                if loop is not None and not loop._event.is_set():
                    # A failed startup can also leave MessageLoop.stop waiting
                    # indefinitely for its internal initialization event.
                    threading.Thread(target=listener.stop, daemon=True).start()
                else:
                    listener.stop()
            for listener in listeners:
                listener.join(timeout=1)
        finally:
            self._keyboard = self._mouse = None
            with self._lock:
                self._capturing = False
                self._down.clear()
                self._modifiers.clear()

    def begin_capture(self) -> None:
        with self._lock:
            self._capturing = True

    def cancel_capture(self) -> None:
        with self._lock:
            self._capturing = False

    def released(self, command: str | None = None) -> bool:
        """Other held shortcuts (such as push-to-talk) must not block this one."""
        with self._lock:
            now = time.monotonic()
            return not self._modifiers and not any(
                press.command and (command is None or press.command == command)
                and press.expires > now for press in self._down.values()
            )

    def _keyboard_filter(self, msg, data) -> bool:
        # LLKHF_INJECTED and LLKHF_LOWER_IL_INJECTED. Never count modifiers
        # pressed by the macro itself (including hold:ctrl) as physical keys.
        if not data.flags & 0x12 and msg in (0x100, 0x101, 0x104, 0x105):
            if self._process(data.vkCode, msg in (0x100, 0x104)):
                self._keyboard.suppress_event()
        # False bypasses pynput's text translation, not OS propagation.
        return False

    def _mouse_filter(self, msg, data) -> bool:
        # Only XBUTTONDOWN / XBUTTONUP, never movement or ordinary clicks.
        if msg in (0x20B, 0x20C) and not data.flags & 0x03:
            button = data.mouseData >> 16
            if button in (1, 2) and self._process(0x04 + button, msg == 0x20B):
                self._mouse.suppress_event()
        return False

    def _process(self, vk: int, down: bool) -> bool:
        """Return whether this one physical event should be suppressed."""
        if not down:
            with self._lock:
                if vk in _MODIFIERS:
                    self._modifiers.discard(vk)
                    previous = None
                else:
                    key = _KEYS.get(0x13 if vk == 0x03 else vk)
                    previous = self._down.pop(key, None)
                    if previous is None:
                        return False
            # Keep the command from key-down even if the bindings have changed.
            # A modifier release can also unblock a pending chord.
            if self.on_release and (previous is None or previous.command):
                self.on_release(previous.command if previous else "")
            return bool(previous and previous.suppress)
        with self._lock:
            if vk in _MODIFIERS:
                self._modifiers.add(vk)
                return False

            # Ctrl+Pause may arrive as VK_CANCEL (Break).
            key = _KEYS.get(0x13 if vk == 0x03 else vk)
            if not key:
                return False
            previous = self._down.get(key)
            if previous and previous.expires > time.monotonic():
                return previous.suppress
            if not self._capturing and key not in self._primaries:
                return False

            modifiers = {_MODIFIERS[code] for code in self._modifiers}
            chord = _chord(modifiers, key)
            capture = self._capturing
            if capture:
                self._capturing = False
                command = None
            elif key == self._panic:
                command = "panic"
            elif "Win" in modifiers:
                command = None
            else:
                command = self._bindings.get(chord)

            # Keep the decision taken on the initial key-down, even if the
            # modifiers, capture mode or configured bindings change mid-press.
            suppress = capture or (command is not None and self._exclusive)
            # Some keyboards never produce a Pause release.
            expires = time.monotonic() + 0.15 if key == "Pause" else float("inf")
            self._down[key] = _Press(suppress, command, expires)

        if capture:
            if "Win" in modifiers:
                chord = "Win+" + chord
            self._on_capture(None if key == "Esc" else chord)
        elif command is not None:
            self._on_trigger(command)
        return suppress

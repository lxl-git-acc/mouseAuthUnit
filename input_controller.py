"""Input emission and ownership of keys held by the macro."""
from __future__ import annotations

import threading

from pynput import keyboard, mouse

from macro_core import Action


class InputController:
    """Translate core actions into pynput events and track held keys."""

    def __init__(self) -> None:
        self.keyboard = keyboard.Controller()
        self.mouse = mouse.Controller()
        self._held_keys: dict[str, object] = {}
        self._held_lock = threading.RLock()

    @staticmethod
    def _key(value: str):
        if len(value) == 1:
            return value
        try:
            return getattr(keyboard.Key, value)
        except AttributeError as exc:
            raise RuntimeError(f"无法执行按键：{value}") from exc

    def execute(self, action: Action) -> None:
        if action.kind == "mouse":
            self.mouse.click(getattr(mouse.Button, str(action.value)), 1)
            return
        if action.kind == "text":
            self.keyboard.type(str(action.value))
            return
        if action.kind == "hold":
            self._hold(str(action.value).split("+"))
            return
        if action.kind == "key":
            self._tap(str(action.value).split("+"))
            return
        raise RuntimeError(f"未知动作类型：{action.kind}")

    def _hold(self, names: list[str]) -> None:
        newly_pressed: list[tuple[str, object]] = []
        with self._held_lock:
            try:
                for name in names:
                    if name in self._held_keys:
                        continue
                    key = self._key(name)
                    self.keyboard.press(key)
                    self._held_keys[name] = key
                    newly_pressed.append((name, key))
            except Exception:
                for name, key in reversed(newly_pressed):
                    try:
                        self.keyboard.release(key)
                    except Exception:
                        pass
                    finally:
                        self._held_keys.pop(name, None)
                raise

    def _tap(self, names: list[str]) -> None:
        pressed: list[object] = []
        with self._held_lock:
            try:
                for name in names:
                    if name in self._held_keys:
                        continue
                    key = self._key(name)
                    self.keyboard.press(key)
                    pressed.append(key)
            finally:
                for key in reversed(pressed):
                    self.keyboard.release(key)

    def release_all(self) -> None:
        """Release every held key; safe to call more than once."""

        with self._held_lock:
            held = list(self._held_keys.values())
            self._held_keys.clear()
            for key in reversed(held):
                try:
                    self.keyboard.release(key)
                except Exception:
                    pass

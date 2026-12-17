"""Input emission and shared ownership of keys held by macros and mappings."""
from __future__ import annotations

import threading

from pynput import keyboard, mouse

from macro_core import Action


class InputController:
    """Translate core actions into pynput events and track held keys."""

    def __init__(self) -> None:
        self.keyboard = keyboard.Controller()
        self.mouse = mouse.Controller()
        # None represents the sequence, each mapping has its own trigger ID.
        self._held_keys: dict[object, set[str | None]] = {}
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
            with self._held_lock:
                # type() sends key-up internally. It must never release a key
                # still owned by a mapping or type under its modifier chord.
                if any(owners - {None} for owners in self._held_keys.values()):
                    raise RuntimeError("请先松开按住映射，再执行文本输入。")
                self.keyboard.type(str(action.value))
            return
        if action.kind in {"hold", "key"}:
            self._press(None, str(action.value), tap=action.kind == "key")
            return
        raise RuntimeError(f"未知动作类型：{action.kind}")

    def press_mapping(self, owner: str, value: str) -> None:
        self._press(owner, value)

    def _press(self, owner: str | None, value: str, *, tap: bool = False) -> None:
        acquired = []
        with self._held_lock:
            try:
                for name in value.split("+"):
                    key = self._key(name)
                    if key not in self._held_keys:
                        self.keyboard.press(key)
                        self._held_keys[key] = set()
                    owners = self._held_keys[key]
                    if owner not in owners:
                        owners.add(owner)
                        acquired.append(key)
            except Exception:
                self._release(owner, acquired)
                raise
            if tap:
                self._release(owner, acquired)

    def _release(self, owner: str | None, keys: list[object] | None = None,
                 *, all_mappings: bool = False) -> None:
        """Release in reverse order, retaining failed keys for later cleanup."""
        with self._held_lock:
            pending = []
            for key in reversed(list(self._held_keys) if keys is None else keys):
                owners = self._held_keys[key]
                remaining = owners & {None} if all_mappings else owners - {owner}
                if remaining:
                    self._held_keys[key] = remaining
                else:
                    pending.append(key)

            # Always attempt the other keys before retrying a failed key-up.
            for _ in range(2):
                failed = []
                for key in pending:
                    try:
                        self.keyboard.release(key)
                    except Exception:
                        failed.append(key)
                    else:
                        del self._held_keys[key]
                if not failed:
                    return
                pending = failed
            raise RuntimeError("无法释放按键：" + "、".join(map(str, pending)))

    def release_mapping(self, owner: str) -> None:
        self._release(owner)

    def release_mappings(self) -> None:
        self._release(None, all_mappings=True)

    def release_all(self) -> None:
        """Release sequence keys without dropping a still-held mapping."""
        self._release(None)

"""Core parsing and execution loop for the mouse macro application."""

from __future__ import annotations

from dataclasses import dataclass
import re
import threading
from typing import Callable, Iterable


@dataclass(frozen=True)
class Action:
    """A single parsed macro action."""

    kind: str
    value: str | int


class SequenceError(ValueError):
    """Raised when a macro sequence contains an invalid action."""


SPECIAL_KEYS = {
    "alt",
    "alt_l",
    "alt_r",
    "alt_gr",
    "backspace",
    "caps_lock",
    "cmd",
    "cmd_l",
    "cmd_r",
    "ctrl",
    "ctrl_l",
    "ctrl_r",
    "delete",
    "down",
    "end",
    "enter",
    "esc",
    "home",
    "insert",
    "left",
    "menu",
    "num_lock",
    "page_down",
    "page_up",
    "pause",
    "print_screen",
    "right",
    "scroll_lock",
    "shift",
    "shift_l",
    "shift_r",
    "space",
    "tab",
    "up",
    *(f"f{number}" for number in range(1, 25)),
}

KEY_ALIASES = {
    "回车": "enter",
    "空格": "space",
    "退格": "backspace",
    "删除": "delete",
    "上": "up",
    "下": "down",
    "左": "left",
    "右": "right",
    "首页": "home",
    "末尾": "end",
    "退出": "esc",
}

MOUSE_ALIASES = {
    "mouse:left": "left",
    "mouse:right": "right",
    "mouse:middle": "middle",
    "鼠标左键": "left",
    "鼠标右键": "right",
    "鼠标中键": "middle",
    "左键": "left",
    "右键": "right",
    "中键": "middle",
}

_WAIT_PATTERN = re.compile(r"^(?:wait|等待)\s*:\s*(\d+)$", re.IGNORECASE)
_TEXT_PATTERN = re.compile(r"^(?:text|文本)\s*:(.*)$", re.IGNORECASE)
_HOLD_PATTERN = re.compile(r"^(?:hold|持续)\s*:\s*(.+)$", re.IGNORECASE)


def _normalise_key(value: str) -> str:
    key = value.strip().lower()
    return KEY_ALIASES.get(key, key)


def _parse_key_value(token: str, line_number: int) -> str:
    parts = [_normalise_key(part) for part in token.split("+")]
    if any(not part for part in parts):
        raise SequenceError(f"第 {line_number} 行的组合键格式不正确：{token}")

    invalid = [key for key in parts if len(key) != 1 and key not in SPECIAL_KEYS]
    if invalid:
        raise SequenceError(
            f"第 {line_number} 行包含不支持的按键“{invalid[0]}”。"
            "可使用单个字符、F1-F24、enter、space、ctrl+c 等。"
        )
    return "+".join(parts)


def _parse_key_action(token: str, line_number: int) -> Action:
    return Action("key", _parse_key_value(token, line_number))


def parse_sequence(source: str) -> list[Action]:
    """Parse one action per line into validated actions.

    Blank lines and lines beginning with ``#`` are ignored.
    """

    actions: list[Action] = []
    for line_number, original in enumerate(source.splitlines(), start=1):
        token = original.strip()
        if not token or token.startswith("#"):
            continue

        lowered = token.lower()
        if lowered in MOUSE_ALIASES:
            actions.append(Action("mouse", MOUSE_ALIASES[lowered]))
            continue

        hold_match = _HOLD_PATTERN.fullmatch(token)
        if hold_match:
            actions.append(Action("hold", _parse_key_value(hold_match.group(1), line_number)))
            continue

        wait_match = _WAIT_PATTERN.fullmatch(token)
        if wait_match:
            milliseconds = int(wait_match.group(1))
            if milliseconds > 3_600_000:
                raise SequenceError(f"第 {line_number} 行的等待时间不能超过 3600000 毫秒。")
            actions.append(Action("wait", milliseconds))
            continue

        text_match = _TEXT_PATTERN.fullmatch(token)
        if text_match:
            text = text_match.group(1)
            if not text:
                raise SequenceError(f"第 {line_number} 行的文本不能为空。")
            if len(text) > 1000:
                raise SequenceError(f"第 {line_number} 行的文本不能超过 1000 个字符。")
            actions.append(Action("text", text))
            continue

        actions.append(_parse_key_action(token, line_number))

    if not actions:
        raise SequenceError("请至少填写一个有效动作。")
    return actions


def find_reserved_keys(actions: Iterable[Action], reserved: set[str]) -> set[str]:
    """Return reserved hotkeys referenced by keyboard actions."""

    conflicts: set[str] = set()
    for action in actions:
        if action.kind not in {"key", "hold"}:
            continue
        keys = set(str(action.value).split("+"))
        conflicts.update(keys & reserved)
    return conflicts


class MacroEngine:
    """Run a sequence once or until stopped on a background thread."""

    def __init__(
        self,
        execute_action: Callable[[Action], None],
        on_finished: Callable[[str | None], None] | None = None,
    ) -> None:
        self._execute_action = execute_action
        self._on_finished = on_finished
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    @property
    def running(self) -> bool:
        thread = self._thread
        return thread is not None and thread.is_alive()

    def start(self, actions: Iterable[Action], interval_ms: int, *, once: bool = False) -> bool:
        action_list = list(actions)
        if not action_list:
            raise ValueError("actions must not be empty")
        if interval_ms < 0:
            raise ValueError("interval_ms must be non-negative")

        with self._lock:
            if self.running:
                return False
            self._stop_event.clear()
            self._thread = threading.Thread(
                target=self._run,
                args=(action_list, interval_ms, once),
                name="macro-worker",
                daemon=True,
            )
            self._thread.start()
        return True

    def stop(self) -> None:
        self._stop_event.set()

    def wait(self, timeout: float | None = None) -> None:
        thread = self._thread
        if thread and thread is not threading.current_thread():
            thread.join(timeout)

    def _execute(self, action: Action) -> None:
        if action.kind != "text":
            self._execute_action(action)
            return
        # Keep typing interruptible, without inserting an interval between chunks.
        text = str(action.value)
        for offset in range(0, len(text), 8):
            if self._stop_event.is_set():
                return
            self._execute_action(Action("text", text[offset:offset + 8]))

    def _run(self, actions: list[Action], interval_ms: int, once: bool) -> None:
        error: str | None = None
        try:
            has_delay = any(
                int(action.value) if action.kind == "wait" else interval_ms
                for action in actions
            )
            while not self._stop_event.is_set():
                for index, action in enumerate(actions):
                    if self._stop_event.is_set():
                        return
                    if action.kind == "wait":
                        delay = int(action.value)
                    else:
                        self._execute(action)
                        delay = 0 if once and index == len(actions) - 1 else interval_ms
                    if delay and self._stop_event.wait(delay / 1000):
                        return
                if once:
                    return
                if not has_delay:
                    # A zero-interval loop (including wait:0) must yield to stop.
                    self._stop_event.wait(0.001)
        except Exception as exc:  # Keep failures from silently killing the worker.
            error = str(exc) or exc.__class__.__name__
        finally:
            self._stop_event.set()
            with self._lock:
                if self._thread is threading.current_thread():
                    self._thread = None
            if self._on_finished:
                self._on_finished(error)

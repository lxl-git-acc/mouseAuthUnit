"""One UI-thread state machine shared by the main window and the overlay."""

from __future__ import annotations

import time
from collections.abc import Callable

from PySide6.QtCore import QObject, Qt, QTimer, Signal, Slot

from macro_core import Action, MacroEngine
from input_controller import InputController


class Runtime(QObject):
    changed = Signal()
    _finished = Signal(object)

    def __init__(self, controller: InputController, released: Callable[[], bool],
                 prepare: Callable[[str], tuple[list[Action], int]]) -> None:
        super().__init__()
        self.controller = controller
        self.engine = MacroEngine(controller.execute, self._worker_finished)
        self.released = released
        self.prepare = prepare
        self.state, self.name, self.message = "idle", "", ""
        self.pending = ""
        self.mode = "toggle"
        self.trigger = ""
        self.mappings: dict[str, str] = {}
        self._mapped_since = 0.0
        self.started = 0.0
        self._deadline = 0.0
        self._not_before = 0.0
        self._closing = False
        self._worker_active = False
        self._failure = ""
        self._poll = QTimer(self)
        self._poll.setInterval(20)
        self._poll.timeout.connect(self._try_start)
        self._finished.connect(self._on_finished, Qt.ConnectionType.QueuedConnection)

    @property
    def busy(self) -> bool:
        return self._worker_active or bool(self.pending or self.mappings)

    @property
    def display_state(self) -> str:
        return "running" if self.mappings and self.state == "idle" else self.state

    @property
    def active_mapping(self) -> str:
        if self.mappings and not (self._worker_active or self.pending):
            return next(reversed(self.mappings.values()))
        return ""

    def elapsed(self) -> str:
        started = self._mapped_since if self.active_mapping else self.started
        total = int(time.monotonic() - started) if started else 0
        hours, rest = divmod(total, 3600)
        minutes, seconds = divmod(rest, 60)
        return (f"{hours:02d}:" if hours else "") + f"{minutes:02d}:{seconds:02d}"

    def _set(self, state: str, message: str = "") -> None:
        self.state, self.message = state, message
        self.changed.emit()

    def _can_start(self) -> bool:
        if self._closing or self._failure:
            return False
        if self.state == "error":
            # Retry residual keys before accepting new input after a driver failure.
            self.stop()
        return self.state != "error"

    def hold(self, name: str, trigger: str) -> None:
        """Direct mappings own their keys independently of the sequence worker."""
        if not trigger or not self._can_start() or trigger in self.mappings:
            return
        try:
            actions, _ = self.prepare(name)
            if not self.mappings:
                self._mapped_since = time.monotonic()
            self.mappings[trigger] = name
            self.controller.press_mapping(trigger, str(actions[0].value))
        except Exception as exc:
            self.stop(f"按住映射失败：{exc}")
            return
        self.changed.emit()

    def release(self, trigger: str) -> None:
        if self._closing:
            return
        if trigger in self.mappings:
            try:
                self.controller.release_mapping(trigger)
            except RuntimeError as exc:
                self.stop(str(exc))
                return
            del self.mappings[trigger]
            self.changed.emit()
        if trigger and self.mode == "repeat" and trigger == self.trigger:
            self._stop_sequence()
        elif self.pending and not self._worker_active:
            QTimer.singleShot(0, self, self._try_start)

    def toggle(self, name: str, *, delay: float = 0.0, mode: str = "toggle",
               trigger: str = "") -> None:
        if not self._can_start():
            return
        if mode == "toggle" and (self._worker_active or self.pending) and name in (self.pending, self.name):
            self._stop_sequence()
            return
        if mode == "once" and (self.pending or self._worker_active) and name == (self.pending or self.name):
            return
        self.mode, self.trigger = mode, trigger
        self.pending = name
        now = time.monotonic()
        self._deadline = now + 5
        self._not_before = now + delay
        if self._worker_active:
            self.engine.stop()
            self._set("switching", f"正在切换至 {name}")
        else:
            self._wait_for_release()

    def _wait_for_release(self) -> None:
        self.name = self.pending
        if time.monotonic() < self._not_before:
            self._set("starting", "2 秒后启动，请切换到目标窗口并移好鼠标。")
        else:
            self._set("waiting", "松开热键后启动")
        # Defer even for a mouse click so a queued emergency stop takes priority.
        self._poll.start()
        if time.monotonic() >= self._not_before:
            QTimer.singleShot(0, self, self._try_start)

    @Slot()
    def _try_start(self) -> None:
        if self._worker_active:
            return
        if not self.pending or self._closing:
            self._poll.stop()
            return
        if time.monotonic() >= self._deadline:
            self.stop("等待按键松开超时，已取消启动。")
            return
        if time.monotonic() < self._not_before:
            return
        if self.mode != "repeat" and not self.released():
            if self.state == "starting":
                self._set("waiting", "松开热键后启动")
            return
        self._poll.stop()
        self.pending = ""
        try:
            actions, interval = self.prepare(self.name)
            if not self.engine.start(actions, interval, once=self.mode == "once"):
                raise RuntimeError("上一个宏尚未停止。")
        except (ValueError, OSError, RuntimeError) as exc:
            self.stop(str(exc))
            return
        self._worker_active = True
        self.started = time.monotonic()
        self._set("running")

    def stop(self, failure: str = "") -> None:
        if self.state == "error" and not self._worker_active:
            try:
                self.controller.release_all()
            except RuntimeError as exc:
                failure = str(exc)
        if self.mappings:
            try:
                self.controller.release_mappings()
                self.mappings.clear()
            except RuntimeError as exc:
                failure = str(exc)
        self._stop_sequence(failure)

    def _stop_sequence(self, failure: str = "") -> None:
        self.trigger = ""
        self.pending = ""
        self._poll.stop()
        self._failure = failure if self._worker_active else ""
        if self._worker_active:
            self.engine.stop()
            self._set("stopping", "正在释放持续按键")
        else:
            self.started = 0
            self._set("error" if failure else "idle", failure)

    def _worker_finished(self, error: str | None) -> None:
        # Release before notifying Qt. Never start the next worker from a hook.
        try:
            self.controller.release_all()
        except RuntimeError as exc:
            error = str(exc)
        if not self._closing:
            self._finished.emit(error)

    @Slot(object)
    def _on_finished(self, error: str | None) -> None:
        self._worker_active = False
        self.started = 0
        if self._closing:
            return
        if error or self._failure:
            self.stop(self._failure or f"执行出错：{error}")
        elif self.pending:
            self._wait_for_release()
        else:
            self.trigger = ""
            self._set("idle")

    def close(self) -> None:
        self._closing = True
        self._poll.stop()
        self.pending = ""
        self.engine.stop()
        self.engine.wait(1.5)
        try:
            self.controller.release_all()
        finally:
            if self.mappings:
                self.controller.release_mappings()
                self.mappings.clear()

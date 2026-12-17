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
        return self._worker_active or bool(self.pending)

    def elapsed(self) -> str:
        total = int(time.monotonic() - self.started) if self.started else 0
        hours, rest = divmod(total, 3600)
        minutes, seconds = divmod(rest, 60)
        return (f"{hours:02d}:" if hours else "") + f"{minutes:02d}:{seconds:02d}"

    def _set(self, state: str, message: str = "") -> None:
        self.state, self.message = state, message
        self.changed.emit()

    def toggle(self, name: str, *, delay: float = 0.0) -> None:
        if self._closing:
            return
        if self.busy and name in (self.pending, self.name):
            self.stop()
            return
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

    @Slot()
    def _try_start(self) -> None:
        if not self.pending or self._closing:
            self._poll.stop()
            return
        if time.monotonic() >= self._deadline:
            self.stop("等待按键松开超时，已取消启动。")
            return
        if time.monotonic() < self._not_before:
            return
        if not self.released():
            if self.state == "starting":
                self._set("waiting", "松开热键后启动")
            return
        self._poll.stop()
        self.pending = ""
        try:
            actions, interval = self.prepare(self.name)
            if not self.engine.start(actions, interval):
                raise RuntimeError("上一个宏尚未停止。")
        except (ValueError, OSError, RuntimeError) as exc:
            self._set("error", str(exc))
            return
        self._worker_active = True
        self.started = time.monotonic()
        self._set("running")

    def stop(self, failure: str = "") -> None:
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
        self.controller.release_all()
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
            self._set("idle")

    def close(self) -> None:
        self._closing = True
        self._poll.stop()
        self.pending = ""
        self.engine.stop()
        self.engine.wait(1.5)
        self.controller.release_all()

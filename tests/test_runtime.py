"""Exercise the real worker and Qt dispatch loop without emitting input."""

import os
import threading
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication

from macro_core import Action
from runtime import Runtime


class SimulatedInput:
    def __init__(self):
        self.log = []
        self.fail_now = threading.Event()

    def execute(self, action):
        self.log.append(("hold", action.value))
        if action.value == "fault":
            # Make the failure happen while the UI has a switch queued.
            self.fail_now.wait(2)
            raise RuntimeError("模拟输入失败")

    def release_all(self):
        self.log.append(("release", None))

    def press_mapping(self, owner, key):
        self.log.append(("mapping", owner))

    def release_mappings(self):
        self.log.append(("clear mappings", None))


class RuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.controller = SimulatedInput()
        self.released = True
        self.runtime = Runtime(self.controller, lambda: self.released, self.prepare)

    def tearDown(self):
        self.controller.fail_now.set()
        self.runtime.close()
        self.runtime.deleteLater()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)

    def prepare(self, name):
        self.controller.log.append(("prepare", name))
        if name == "invalid":
            raise ValueError("模拟配置错误")
        return [Action("hold", name), Action("wait", 60_000)], 0

    def until(self, condition):
        deadline = time.monotonic() + 2
        while not condition():
            self.app.processEvents()
            if time.monotonic() > deadline:
                self.fail(f"state={self.runtime.state}, message={self.runtime.message}, "
                          f"log={self.controller.log}")
            time.sleep(0.001)

    def expect_running(self, name):
        self.until(lambda: self.runtime.state == "error" or (
            self.runtime.state == "running" and ("hold", name) in self.controller.log
        ))
        self.assertEqual(self.runtime.state, "running", self.runtime.message)
        self.assertEqual(self.runtime.name, name)

    def test_release_gate_then_same_hotkey_stops_and_releases(self):
        rt = self.runtime
        self.released = False
        rt.toggle("A")
        rt._try_start()
        self.assertEqual(rt.state, "waiting")
        self.assertTrue(rt.busy)
        self.assertEqual(self.controller.log, [])
        self.released = True
        self.expect_running("A")
        rt.toggle("A")
        self.assertEqual(rt.state, "stopping")
        self.until(lambda: rt.state == "idle")
        self.assertFalse(rt.busy)
        self.assertEqual(rt.elapsed(), "00:00")
        self.assertEqual(self.controller.log, [
            ("prepare", "A"), ("hold", "A"), ("release", None),
        ])

    def test_emergency_cancels_wait_before_first_action(self):
        rt = self.runtime
        self.released = False
        rt.toggle("A")
        rt.stop()
        self.released = True
        rt._try_start()  # A timer callback already queued before the stop.
        self.assertEqual(rt.state, "idle")
        self.assertFalse(rt.busy)
        self.assertFalse(rt._poll.isActive())
        self.assertEqual(self.controller.log, [])

    def test_emergency_cancels_switch_while_worker_is_stopping(self):
        rt = self.runtime
        rt.toggle("A")
        self.expect_running("A")
        rt.toggle("B")
        self.assertEqual(rt.state, "switching")
        rt.stop()
        self.until(lambda: rt.state == "idle")
        self.assertFalse(rt.pending)
        self.assertFalse(rt.busy)
        self.assertEqual(self.controller.log, [
            ("prepare", "A"), ("hold", "A"), ("release", None),
        ])

    def test_switch_releases_before_next_profile_and_waits_for_modifiers(self):
        rt = self.runtime
        rt.toggle("A")
        self.expect_running("A")
        self.released = False
        rt.toggle("B")
        self.until(lambda: rt.state == "waiting")
        rt._try_start()
        self.assertEqual(self.controller.log, [
            ("prepare", "A"), ("hold", "A"), ("release", None),
        ])
        self.released = True
        self.expect_running("B")
        self.assertEqual(self.controller.log[-2:], [("prepare", "B"), ("hold", "B")])

    def test_timeout_does_not_poison_later_switch(self):
        rt = self.runtime
        self.released = False
        with patch("runtime.time") as clock:
            clock.monotonic.return_value = 40.0
            rt.toggle("A")
            clock.monotonic.return_value = 45.1
            rt._try_start()
        self.assertEqual(rt.state, "error")
        self.assertIn("超时", rt.message)
        self.assertFalse(rt.busy)
        self.assertEqual(self.controller.log, [])
        self.released = True
        rt.toggle("A")
        self.expect_running("A")
        rt.toggle("B")
        self.expect_running("B")

    def test_worker_failure_releases_and_cancels_pending_switch_then_recovers(self):
        rt = self.runtime
        rt.toggle("fault")
        self.expect_running("fault")
        rt.toggle("B")
        self.controller.fail_now.set()
        self.until(lambda: rt.state == "error")
        self.assertIn("模拟输入失败", rt.message)
        self.assertFalse(rt.busy)
        self.assertEqual(self.controller.log, [
            ("prepare", "fault"), ("hold", "fault"), ("release", None),
        ])
        rt.toggle("A")
        self.expect_running("A")
        rt.toggle("B")
        self.expect_running("B")

    def test_invalid_profile_never_starts_a_worker(self):
        rt = self.runtime
        rt.toggle("invalid")
        self.until(lambda: rt.state == "error")
        self.assertIn("模拟配置错误", rt.message)
        self.assertFalse(rt.busy)
        self.assertFalse(rt.engine.running)
        self.assertEqual(self.controller.log, [("prepare", "invalid")])

    def test_error_while_mapping_is_down_releases_it(self):
        rt = self.runtime
        rt.hold("voice", "Mouse5")
        rt.toggle("invalid")
        self.until(lambda: rt.state == "error")
        self.assertFalse(rt.busy)
        self.assertEqual(self.controller.log[-1], ("clear mappings", None))

    def test_key_up_failure_blocks_switch_and_emergency_can_retry(self):
        rt = self.runtime
        rt.toggle("A")
        self.expect_running("A")
        with patch.object(self.controller, "release_all", side_effect=RuntimeError("松开失败")):
            rt.toggle("B")
            self.until(lambda: rt.state == "error")
            self.assertIn("松开失败", rt.message)
            rt.toggle("C")
            self.assertFalse(rt.busy)
            self.assertNotIn(("prepare", "B"), self.controller.log)
            self.assertNotIn(("prepare", "C"), self.controller.log)
        rt.stop()
        self.assertEqual(self.controller.log[-1], ("release", None))
        self.assertEqual(rt.state, "idle")

    def test_released_repeat_cannot_restart_after_switch(self):
        rt = self.runtime
        rt.toggle("A")
        self.expect_running("A")
        rt.toggle("B", mode="repeat", trigger="Mouse4")
        rt.release("Mouse4")
        self.until(lambda: not rt.busy)
        self.assertNotIn(("prepare", "B"), self.controller.log)

    def test_release_event_starts_without_waiting_for_poll(self):
        rt = self.runtime
        self.released = False
        rt.toggle("A")
        self.app.processEvents()
        rt._poll.stop()
        self.released = True
        rt.release("A")
        self.expect_running("A")


if __name__ == "__main__":
    unittest.main()

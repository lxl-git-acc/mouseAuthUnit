"""End-to-end editor and overlay checks without desktop hooks or generated input."""
import os
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QTimer
from PySide6.QtWidgets import QApplication

from main import MacroApp
from profiles import Profile, Settings, config_path, load_config


class WindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        for context in (patch.dict(os.environ, APPDATA=directory.name),
                        patch("main.probe_hotkey", return_value=None),
                        patch("dialogs.probe_hotkey", return_value=None)):
            context.start()
            self.addCleanup(context.stop)
        self.controller = MagicMock()
        self.manager = MagicMock()
        self.manager.released.return_value = True
        settings = Settings([Profile("A", "Ctrl+Alt+1", 230, "hold:w\nwait:60000"),
                             Profile("B", "Mouse4", 310, "wait:60000")], "A")
        self.w = MacroApp(manager_factory=lambda *_: self.manager,
                          controller=self.controller, settings=settings)
        self.w.show()
        self.app.processEvents()

    def tearDown(self):
        self.w.close()
        self.w.ball.deleteLater()
        self.w.deleteLater()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)

    def wait_for(self, condition):
        deadline = time.monotonic() + 2
        while not condition():
            self.app.processEvents()
            if time.monotonic() > deadline:
                self.fail(f"{self.w.runtime.state} {self.w.runtime.message}")
            time.sleep(0.002)

    def test_profile_switch_and_themes_do_not_overwrite_unsaved_fields(self):
        w = self.w
        self.assertEqual(w.editor.toPlainText(), "hold:w\nwait:60000")
        self.assertEqual(w.delay.value(), 230)
        self.assertFalse(w._dirty)
        w.delay.setValue(123)
        w.editor.setPlainText("wait:999")
        w._select("B")
        w.settings.theme = "dark"
        w._apply_theme()
        self.assertEqual(w.editor.toPlainText(), "wait:60000")
        self.assertFalse(config_path().exists())
        w._select("A")
        self.assertEqual((w.delay.value(), w.editor.toPlainText()), (123, "wait:999"))
        self.assertTrue(w._save())
        self.assertEqual(w.settings, load_config())

    def test_hotkey_capture_cancel_and_unbind(self):
        for value, expected in (("Mouse5", "Mouse5"), (None, "Mouse5"), ("", "")):
            QTimer.singleShot(5, lambda v=value: self.w.captured.emit(v))
            self.w._bind()
            self.assertEqual(self.w.current.hotkey, expected)
        self.assertEqual(self.manager.begin_capture.call_count, 3)
        self.assertEqual(self.manager.cancel_capture.call_count, 3)
        self.assertNotIn("profile:A", self.manager.update.call_args.args[0])
        self.controller.execute.assert_not_called()

    def test_global_preferences_and_current_hotkey(self):
        def change():
            dlg = QApplication.activeModalWidget()
            QTimer.singleShot(10, lambda: self.w.captured.emit("Mouse5"))
            dlg.key_buttons["current_key"].click()
            dlg.exclusive.setCurrentIndex(1)
            dlg.click_toggle.setChecked(True)
            dlg.theme.setCurrentIndex(2)
            dlg.accept()

        QTimer.singleShot(10, change)
        self.w._preferences()
        stored = load_config()
        self.assertEqual(stored.current_key, "Mouse5")
        self.assertFalse(stored.exclusive)
        self.assertTrue(stored.click_toggle)
        self.assertTrue(self.w.dark)
        self.assertEqual(self.manager.update.call_args.args[0]["current"], "Mouse5")

    def test_overlay_and_editor_share_run_switch_and_stop(self):
        w = self.w
        w.triggered.emit("float")
        self.wait_for(w.ball.isVisible)
        self.assertFalse(w.isVisible())
        w.triggered.emit("profile:A")
        self.wait_for(lambda: w.runtime.state == "running")
        self.assertTrue(w.editor.isReadOnly())
        self.assertEqual(w.ball._status[:2], ("running", "A"))
        w.ball.profile_requested.emit("B")
        self.wait_for(lambda: w.runtime.state == "running" and w.current.name == "B")
        self.assertEqual(load_config().active_profile, "B")
        self.controller.release_all.assert_called_once()
        w.ball.restore_requested.emit()
        self.assertTrue(w.isVisible())
        self.assertFalse(w.ball.isVisible())
        w.triggered.emit("panic")
        self.wait_for(lambda: w.runtime.state == "idle")
        self.assertFalse(w.editor.isReadOnly())
        self.assertEqual(w.ball._status[:2], ("idle", "B"))
        self.assertFalse(w._dirty)

    def test_panic_cancels_pending_click_and_waiting_hotkey(self):
        self.w.collapse()
        self.manager.released.return_value = False
        self.w.triggered.emit("current")
        self.wait_for(lambda: self.w.runtime.state == "waiting")
        self.w.ball._click.start(500)
        self.w.triggered.emit("panic")
        self.wait_for(lambda: not self.w.runtime.busy)
        self.assertFalse(self.w.ball._click.isActive())
        self.controller.execute.assert_not_called()

    def test_start_button_gives_time_to_move_pointer_and_can_be_cancelled(self):
        self.w.toggle_btn.click()
        self.assertEqual(self.w.runtime.state, "starting")
        self.assertTrue(self.w.editor.isReadOnly())
        self.w.panic_btn.click()
        self.assertFalse(self.w.runtime.busy)
        self.controller.execute.assert_not_called()

    def test_pending_profile_shown_before_trigger_release(self):
        self.manager.released.return_value = False
        self.w.triggered.emit("profile:B")
        self.wait_for(lambda: self.w.runtime.state == "waiting")
        self.assertEqual(self.w.ball._status[:2], ("waiting", "B"))
        self.assertEqual(self.w.current.name, "B")
        self.controller.execute.assert_not_called()

    def test_listener_failure_stops_execution(self):
        w = self.w
        w.toggle_current()
        self.wait_for(lambda: w.runtime.state == "running")
        self.manager.is_alive.return_value = False
        w._tick()
        self.wait_for(lambda: w.runtime.state == "error")
        self.assertFalse(w.runtime.busy)
        self.assertIn("监听", w.runtime.message)

    def test_invalid_other_profile_shows_error_without_saving(self):
        w = self.w
        w._select("B")
        w.editor.setPlainText("unknown-key")
        w.triggered.emit("profile:A")
        self.wait_for(lambda: w.runtime.state == "error")
        self.assertIn("B", w.runtime.message)
        self.assertFalse(config_path().exists())
        self.controller.execute.assert_not_called()


if __name__ == "__main__":
    unittest.main()

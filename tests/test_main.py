"""End-to-end editor and overlay checks without desktop hooks or generated input."""
import os
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from main import MacroApp
from hotkeys import HotkeyManager
from macro_core import Action
from profiles import Profile, Settings, config_path, load_config, save_config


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

    def test_reference_inserts_whole_line_and_preserves_history_on_reselect(self):
        w = self.w
        before = w.current.sequence
        w.help.click()
        self.assertTrue(w.reference.isVisible())
        self.assertIsNone(QApplication.activeModalWidget())
        w.reference.buttons["wait:500"].click()
        self.assertEqual(w.current.sequence, "hold:w\nwait:500\nwait:60000")
        self.assertEqual(w.editor.textCursor().selectedText(), "500")
        self.assertEqual(w.line_info.text(), "第 2 行")
        w._selected.click()
        w.undo_btn.click()
        self.assertEqual(w.current.sequence, before)
        w.redo_btn.click()
        self.assertIn("wait:500", w.current.sequence)
        w.reference.modes_tab.click()
        self.assertTrue(w.reference.modes.isVisible())
        pos = w.editor.textCursor().position()
        QTest.keyClick(w.editor, Qt.Key_Escape)
        self.assertTrue(w.reference.isHidden())
        self.assertFalse(w.help.isChecked())
        self.assertEqual(w.editor.textCursor().position(), pos)

    def test_insert_on_blank_line_and_show_parse_error_without_saving(self):
        w = self.w
        w.editor.setPlainText("  \n# 备注\nbad-key-name")
        w.help.click()
        w.reference.buttons["mouse:right"].click()
        self.assertEqual(w.current.sequence, "mouse:right\n# 备注\nbad-key-name")
        self.assertEqual(w.count.text(), "2 个动作")
        self.wait_for(lambda: "第 3 行" in w.mode_hint.toolTip())
        self.assertFalse(config_path().exists())
        self.controller.execute.assert_not_called()

    def test_mapping_example_keeps_comments_and_can_be_undone(self):
        w = self.w
        original = "# 语音\nv\n# 结束\nwait:10"
        self.set_mode("按住映射", original)
        w.help.click()
        self.assertIn("按住映射", w.mode_hint.toolTip())
        self.assertEqual({k for k, b in w.reference.buttons.items() if b.isVisible()}, {"space", "ctrl+c"})
        w.reference.buttons["ctrl+c"].click()
        self.assertEqual(w.current.sequence, "# 语音\nctrl+c\n# 结束")
        self.assertEqual(w.editor.textCursor().selectedText(), "ctrl+c")
        w.undo_btn.click()
        self.assertEqual(w.current.sequence, original)
        w.editor.setPlainText("# 备注")
        w.reference.buttons["space"].click()
        self.assertEqual(w.current.sequence, "# 备注\nspace")

    def test_save_shortcut_and_notice_do_not_resize_editor_or_shadow_a_hotkey(self):
        w = self.w
        w.editor.setFocus()
        height = w.editor.height()
        w.delay.setValue(321)
        self.app.processEvents()
        self.assertEqual(w.editor.height(), height)
        QTest.keyClick(w.editor, Qt.Key_S, Qt.ControlModifier)
        self.assertEqual(load_config().profiles[0].interval_ms, 321)
        self.assertFalse(w._dirty)
        self.assertEqual(w.editor.height(), height)
        w.settings.current_key = "Ctrl+S"
        w._sync_bindings()
        self.assertNotIn("Ctrl+S", w.save_btn.toolTip())
        w.delay.setValue(123)
        QTest.keyClick(w.editor, Qt.Key_S, Qt.ControlModifier)
        self.assertTrue(w._dirty)
        self.assertEqual(load_config().profiles[0].interval_ms, 321)

    def test_reference_read_only_during_start_and_editable_after_panic(self):
        w = self.w
        w.help.click()
        insert = w.reference.buttons["space"]
        insert.click()
        text = w.current.sequence
        w.toggle_btn.click()
        self.assertFalse(w.undo_btn.isEnabled())
        self.assertFalse(insert.isEnabled())
        insert.click()
        self.assertEqual(w.editor.toPlainText(), text)
        w.panic_btn.click()
        self.assertTrue(insert.isEnabled())
        self.assertTrue(w.undo_btn.isEnabled())
        self.controller.execute.assert_not_called()

    def test_small_window_reveals_selected_profile_and_keeps_long_labels_accessible(self):
        w = self.w
        w.resize(798, 535)
        w.settings.profiles.extend(Profile(f"配置{i}") for i in range(20))
        long_name = "长配置名称" * 10
        key = "Ctrl+Alt+Shift+PrintScreen"
        w.settings.profiles.append(Profile(long_name, key))
        w._select(long_name, sync_bindings=True)
        w.help.click()
        bar = w.scroll.verticalScrollBar()
        self.wait_for(lambda: bar.value() == bar.maximum() > 0)
        self.assertEqual(w.title.toolTip(), long_name)
        self.assertIn(key, w.binding.toolTip())
        self.assertEqual(w.width(), 798)
        self.assertGreaterEqual(w.editor.width(), 200)
        w.copy_btn.click()
        self.wait_for(lambda: bar.value() == bar.maximum() and w._selected.isVisible())
        self.assertTrue(w._selected.name.endswith("副本"))

    def test_hotkey_capture_cancel_and_unbind(self):
        for value, expected in (("Mouse5", "Mouse5"), (None, "Mouse5"), ("", "")):
            QTimer.singleShot(5, lambda v=value: self.w.captured.emit(v))
            self.w._bind()
            self.assertEqual(self.w.current.hotkey, expected)
        self.assertEqual(self.manager.begin_capture.call_count, 3)
        self.assertEqual(self.manager.cancel_capture.call_count, 3)
        self.assertNotIn("profile:A", self.manager.update.call_args.args[0])
        self.controller.execute.assert_not_called()

    def test_rename_and_delete_require_explicit_confirmation_and_keep_last_profile(self):
        w = self.w
        with patch.object(w, "_prompt", return_value="测试配置"):
            w.rename_btn.click()
        self.assertEqual(w._selected.name, "测试配置")
        self.assertIn("profile:测试配置", self.manager.update.call_args.args[0])
        QTimer.singleShot(5, lambda: QTest.keyClick(QApplication.activeModalWidget(), Qt.Key_Return))
        w.delete_btn.click()
        self.assertEqual(w.current.name, "测试配置")

        def confirm():
            box = QApplication.activeModalWidget()
            next(btn for btn in box.buttons() if btn.text() == "删除").click()

        QTimer.singleShot(5, confirm)
        w.delete_btn.click()
        self.assertEqual(w.current.name, "B")
        self.assertFalse(w.delete_btn.isEnabled())
        self.assertNotIn("profile:测试配置", self.manager.update.call_args.args[0])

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

    def set_mode(self, mode, text):
        self.w.editor.setPlainText(text)
        self.w.execution_mode.setCurrentText(mode)

    def simulated_hooks(self):
        # Feed only in-process events; never install desktop hooks.
        hk = HotkeyManager(self.w.triggered.emit, self.w.captured.emit)
        hk.update(*self.manager.update.call_args.args)
        hk.on_release = self.manager.on_release
        self.manager.released.side_effect = hk.released
        return hk

    def test_copy_duplicates_actions_with_no_trigger_and_reopens_in_matching_mode(self):
        w = self.w
        self.set_mode("按住执行", "e\nwait:180")
        w.copy_btn.click()
        self.assertEqual(w.current, Profile("A 副本", "", 230, "e\nwait:180", "repeat"))
        w.editor.setPlainText("k")
        w._select("A")
        self.assertEqual(w.editor.toPlainText(), "e\nwait:180")
        w.copy_btn.click()
        self.assertEqual(w.current.name, "A 副本 2")
        self.assertTrue(w._save())
        self.assertEqual(w.settings, load_config())
        self.controller.execute.assert_not_called()
        with patch.object(w, "_prompt", return_value="新配置"):
            w._new()
        self.assertEqual(w.current.mode, "once")

    def test_cached_single_shot_and_invalidation(self):
        w = self.w
        w._select("B")
        self.set_mode("单次执行", "m")
        self.assertTrue(w._save())
        hk = self.simulated_hooks()
        with patch("main.save_config", wraps=save_config) as save:
            hk._process(5, True)
            hk._process(5, True)
            self.wait_for(lambda: self.controller.execute.called and not w.runtime.busy)
            self.controller.execute.assert_called_once_with(Action("key", "m"))
            hk._process(5, False)
            save.assert_not_called()
            w.editor.setPlainText("b")
            hk._process(5, True)
            self.wait_for(lambda: self.controller.execute.call_count == 2 and not w.runtime.busy)
            self.controller.execute.assert_called_with(Action("key", "b"))
            save.assert_called_once()
            hk._process(5, False)

    def test_push_to_talk_does_not_block_or_get_released_by_single_shot(self):
        w = self.w
        w.current.hotkey = "Mouse5"
        self.set_mode("按住映射", "v")
        w._select("B")
        self.set_mode("单次执行", "m")
        w._sync_bindings()
        hk = self.simulated_hooks()
        hk._process(6, True)
        self.wait_for(lambda: w.runtime.display_state == "running")
        self.controller.press_mapping.assert_called_once_with("profile:A", "v")
        self.assertTrue(w.editor.isReadOnly())
        hk._process(5, True)
        hk._process(5, False)
        self.wait_for(lambda: self.controller.execute.called and w.runtime.active_mapping == "A")
        self.controller.execute.assert_called_once_with(Action("key", "m"))
        self.controller.release_mapping.assert_not_called()
        self.controller.release_mappings.assert_not_called()
        self.assertEqual(w.ball._status[:2], ("running", "A"))
        hk._process(6, False)
        self.wait_for(lambda: not w.runtime.busy)
        self.controller.release_mapping.assert_called_once_with("profile:A")

    def test_repeat_and_current_hotkey_release_interrupt_wait(self):
        w = self.w
        self.set_mode("按住执行", "e\nwait:60000")
        w.settings.current_key = "Mouse5"
        w._sync_bindings()
        self.manager.released.return_value = False
        hk = self.simulated_hooks()
        hk._process(6, True)
        self.wait_for(lambda: self.controller.execute.called)
        self.assertTrue(w.runtime.busy)
        hk._process(6, False)
        self.wait_for(lambda: not w.runtime.busy)
        self.controller.release_all.assert_called_once()

    def test_hold_button_only_taps_and_panic_releases_all_mappings(self):
        w = self.w
        w._select("B")
        self.set_mode("按住映射", "v")
        self.assertFalse(w.delay.isEnabled())
        w.ball.toggle_requested.emit()
        self.wait_for(lambda: self.controller.execute.called and not w.runtime.busy)
        self.controller.execute.assert_called_once_with(Action("key", "v"))
        self.controller.press_mapping.assert_not_called()
        w.triggered.emit("profile:B")
        self.wait_for(lambda: w.runtime.busy)
        w.triggered.emit("panic")
        self.wait_for(lambda: not w.runtime.busy)
        self.controller.release_mappings.assert_called_once()

    def test_through_overlay_recovers_if_hotkeys_fail(self):
        w = self.w
        w.settings.ball_passthrough = True
        w._sync_bindings()
        w.collapse()
        self.assertTrue(w.ball.isVisible())
        self.manager.is_alive.return_value = False
        w._tick()
        self.assertTrue(w.isVisible())
        self.assertFalse(w.ball.isVisible())
        self.assertIn("监听", w._last_notice)

    def test_sound_only_on_state_transitions(self):
        w = self.w
        w.settings.sound = True
        with patch.object(w, "_play_sound") as play:
            w.triggered.emit("profile:A")
            self.wait_for(lambda: w.runtime.state == "running")
            w._tick()
            play.assert_called_once_with(True)
            w.emergency_stop()
            self.wait_for(lambda: not w.runtime.busy)
            play.assert_called_with(False)
            self.assertEqual(play.call_count, 2)


if __name__ == "__main__":
    unittest.main()

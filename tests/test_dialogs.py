"""Preferences are staged in the dialog until the user saves them."""
import os
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QPushButton, QTabWidget, QWidget

from dialogs import CaptureDialog, Preferences, ProfileNameDialog
from profiles import default_settings
from widgets import palette, styles


class PreferencesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.owner = QWidget()
        self.owner.colors = palette(False)
        self.owner.setStyleSheet(styles(self.owner.colors))
        self.settings = default_settings()

    def tearDown(self):
        self.owner.deleteLater()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_profile_name_must_be_unique_before_enter_can_confirm(self):
        self.owner.settings = self.settings
        dialog = ProfileNameDialog(self.owner, "新建配置")
        dialog.show()
        self.assertFalse(dialog.confirm.isEnabled())
        dialog.field.setText(f" {self.settings.active_profile} ")
        self.assertIn("已被使用", dialog.hint.text())
        QTest.keyClick(dialog.field, Qt.Key_Return)
        self.assertTrue(dialog.isVisible())
        dialog.field.setText("按住说话")
        self.assertTrue(dialog.confirm.isEnabled())
        QTest.keyClick(dialog.field, Qt.Key_Return)
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)

    def test_rename_selects_original_name_and_escape_cancels(self):
        self.owner.settings = self.settings
        dialog = ProfileNameDialog(self.owner, "重命名配置", self.settings.active_profile)
        dialog.show()
        self.assertEqual(dialog.field.selectedText(), self.settings.active_profile)
        self.assertFalse(dialog.confirm.isEnabled())
        dialog.field.setText("新的名字")
        QTest.keyClick(dialog.field, Qt.Key_Escape)
        self.assertFalse(dialog.isVisible())
        self.assertEqual(dialog.result(), QDialog.DialogCode.Rejected)

    def test_capture_countdown_and_unbind(self):
        manager = Mock()
        dialog = CaptureDialog(self.owner, "配置触发热键", manager, True, "Mouse4")
        dialog.show()
        self.assertIn("秒后取消", dialog.countdown.text())
        manager.begin_capture.assert_called_once()
        clear = next(btn for btn in dialog.findChildren(QPushButton) if btn.text() == "解除绑定")
        clear.click()
        self.assertEqual(dialog.value, "")
        self.assertFalse(dialog.timer.isActive())
        self.assertFalse(dialog._tick.isActive())
        manager.cancel_capture.assert_called_once()

    def test_panic_capture_timeout_cannot_clear_the_binding(self):
        dialog = CaptureDialog(self.owner, "紧急停止", Mock(), False, "Pause")
        dialog.show()
        self.assertNotIn("解除绑定", [btn.text() for btn in dialog.findChildren(QPushButton)])
        dialog.timer.timeout.emit()
        self.assertIsNone(dialog.value)
        self.assertFalse(dialog.isVisible())

    def test_restore_hotkey_edit_from_overlay_is_synced_in_both_tabs(self):
        self.settings.float_key = ""
        dlg = Preferences(self.owner, Mock(), self.settings)
        dlg.findChild(QTabWidget).setCurrentIndex(1)
        dlg.show()
        self.assertIn("点击录入", dlg.restore_key.text())
        with patch("dialogs.assign_key", return_value=True) as capture:
            dlg.settings.float_key = "Ctrl+Alt+M"
            dlg.restore_key.click()
            capture.assert_called_once()
            self.assertIn("Ctrl+Alt+M", dlg.restore_key.text())
            self.assertEqual(dlg.key_buttons["float_key"].text(), dlg.restore_key.text())
            self.assertTrue(dlg.ball_passthrough.isEnabled())
        dlg.reject()
        self.assertEqual(self.settings.float_key, "")

    def test_compact_settings_fit_small_screen_with_long_restore_key(self):
        class SmallScreenPreferences(Preferences):
            def screen(self):
                screen = Mock()
                screen.availableGeometry.return_value.height.return_value = 480
                return screen

        self.settings.float_key = "Ctrl+Alt+Shift+PrintScreen"
        self.settings.ball_passthrough = True
        for dark in (False, True):
            self.owner.colors = palette(dark)
            self.owner.setStyleSheet(styles(self.owner.colors))
            dlg = SmallScreenPreferences(self.owner, None, self.settings)
            dlg.findChild(QTabWidget).setCurrentIndex(1)
            dlg.show()
            self.app.processEvents()
            self.assertLessEqual(dlg.height(), 450)
            self.assertLessEqual(dlg.width(), 600)
            self.assertGreaterEqual(dlg.overlay_hint.height(), dlg.overlay_hint.heightForWidth(dlg.overlay_hint.width()))
            dlg.reject()

    def test_preview_and_cancel_do_not_change_original_preferences(self):
        dlg = Preferences(self.owner, None, self.settings)
        dlg.ball_size.setValue(90)
        dlg.ball_opacity.setValue(35)
        dlg.ball_minimal.setChecked(True)
        dlg.ball_locked.setChecked(True)
        dlg.sound.setChecked(True)
        self.assertEqual(dlg.preview.pixmap().deviceIndependentSize().width(), 90)
        self.assertEqual(dlg.opacity_effect.opacity(), 0.35)
        dlg.reject()
        self.assertEqual(self.settings, default_settings())

    def test_accept_and_reopen_overlay_preferences(self):
        dlg = Preferences(self.owner, None, self.settings)
        dlg.ball_size.setValue(36)
        dlg.ball_opacity.setValue(30)
        dlg.ball_minimal.setChecked(True)
        dlg.ball_locked.setChecked(True)
        dlg.sound.setChecked(True)
        dlg.accept()
        self.assertEqual((dlg.settings.ball_size, dlg.settings.ball_opacity), (36, 30))
        self.assertTrue(dlg.settings.ball_minimal and dlg.settings.ball_locked and dlg.settings.sound)
        restored = Preferences(self.owner, None, dlg.settings)
        self.assertEqual(restored.ball_size.value(), 36)
        self.assertEqual(restored.ball_opacity.value(), 30)
        self.assertTrue(restored.ball_minimal.isChecked())
        self.assertTrue(restored.ball_locked.isChecked())
        self.assertTrue(restored.sound.isChecked())

    def test_passthrough_requires_a_way_to_restore_the_editor(self):
        self.settings.float_key = ""
        dlg = Preferences(self.owner, None, self.settings)
        self.assertFalse(dlg.ball_passthrough.isEnabled())
        with patch("dialogs.assign_key", return_value=True):
            dlg.settings.float_key = "Mouse4"
            dlg.capture("float_key", "恢复")
            self.assertTrue(dlg.ball_passthrough.isEnabled())
            dlg.ball_passthrough.setChecked(True)
            self.assertFalse(dlg.click_toggle.isEnabled())
            self.assertFalse(dlg.ball_locked.isEnabled())
            self.assertIn("Mouse4", dlg.overlay_hint.text())
            dlg.accept()
            self.assertTrue(dlg.settings.ball_passthrough)
            restored = Preferences(self.owner, None, dlg.settings)
            restored.settings.float_key = ""
            restored.capture("float_key", "恢复")
            self.assertFalse(restored.ball_passthrough.isEnabled())
            self.assertFalse(restored.ball_passthrough.isChecked())
            self.assertTrue(restored.click_toggle.isEnabled())
            restored.accept()
            self.assertFalse(restored.settings.ball_passthrough)

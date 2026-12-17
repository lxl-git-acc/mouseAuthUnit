import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication

from floating import FloatingBall, _bounded
from profiles import default_settings


class FloatingBallTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.ball = FloatingBall()
        self.ball.configure([("连点", "Ctrl+Alt+1"), ("按键", "")], "Pause", True, False)
        self.ball.set_status("running", "连点", "Ctrl+Alt+1", 150, "00:12", "")
        self.ball.show_at((80, 120))
        self.app.processEvents()

    def tearDown(self):
        self.ball.hide()
        self.ball.deleteLater()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)

    def send_mouse(self, kind, local, button, buttons):
        # Only deliver a synthetic Qt event to this widget, never to the desktop.
        event = QMouseEvent(kind, QPointF(local), QPointF(self.ball.mapToGlobal(local)),
                            button, buttons, Qt.NoModifier)
        self.app.sendEvent(self.ball, event)

    def click(self, button=Qt.LeftButton):
        center = self.ball.rect().center()
        self.send_mouse(QEvent.MouseButtonPress, center, button, button)
        self.send_mouse(QEvent.MouseButtonRelease, center, button, Qt.NoButton)

    def test_hover_details_and_menu_are_nonactivating_and_hide_with_ball(self):
        detail = self.ball._details
        for widget in (self.ball, detail):
            self.assertTrue(widget.windowFlags() & Qt.WindowDoesNotAcceptFocus)
            self.assertTrue(widget.windowFlags() & Qt.WindowStaysOnTopHint)
            self.assertTrue(widget.testAttribute(Qt.WA_ShowWithoutActivating))
        self.ball._show_details()
        self.assertEqual(detail.name.text(), "连点")
        self.assertEqual(detail.key.text(), "Ctrl+Alt+1")
        self.assertEqual(detail.clock.text(), "00:12")
        self.assertIn("150 ms", detail.note.text())
        self.assertFalse(detail.profiles.isVisible())
        self.click(Qt.RightButton)
        self.assertTrue(detail.profiles.isVisible())
        self.ball.hide()
        self.assertFalse(detail.isVisible())

    def test_menu_starts_unbound_profile_and_panic_cancels_deferred_click(self):
        log = []
        self.ball.profile_requested.connect(log.append)
        self.ball.panic_requested.connect(lambda: log.append("panic"))
        self.click(Qt.RightButton)
        menu = self.ball._details.profiles
        menu.itemClicked.emit(menu.item(1))
        self.assertEqual(log, ["按键"])
        self.click()
        self.assertTrue(self.ball._click.isActive())
        self.ball._show_details()
        self.ball._details.panic.click()
        self.assertFalse(self.ball._click.isActive())
        self.assertEqual(log, ["按键", "panic"])

    def test_single_click_fires_once_unless_cancelled_by_emergency_stop(self):
        log = []
        self.ball.toggle_requested.connect(lambda: log.append("toggle"))
        self.ball.set_status("idle", "连点", "Ctrl+Alt+1", 150, "00:00", "")
        self.click()
        self.assertTrue(self.ball._click.isActive())
        self.ball.cancel_pending_click()
        self.assertFalse(self.ball._click.isActive())
        self.click()
        self.assertTrue(self.ball._click.isActive())
        self.ball._click.setInterval(0)  # Expire the double-click window without sleeping.
        self.app.processEvents()
        self.app.processEvents()
        self.assertEqual(log, ["toggle"])

    def test_panic_while_click_is_still_held_discards_release(self):
        point = self.ball.rect().center()
        self.send_mouse(QEvent.MouseButtonPress, point, Qt.LeftButton, Qt.LeftButton)
        self.ball.cancel_pending_click()
        self.send_mouse(QEvent.MouseButtonRelease, point, Qt.LeftButton, Qt.NoButton)
        self.assertFalse(self.ball._click.isActive())

    def test_double_click_only_restores_and_drag_only_moves(self):
        log = []
        self.ball.toggle_requested.connect(lambda: log.append("toggle"))
        self.ball.restore_requested.connect(lambda: log.append("restore"))
        self.ball.position_changed.connect(lambda x, y: log.append((x, y)))
        self.click()
        self.send_mouse(QEvent.MouseButtonDblClick, QPoint(33, 33), Qt.LeftButton, Qt.LeftButton)
        self.send_mouse(QEvent.MouseButtonRelease, QPoint(33, 33), Qt.LeftButton, Qt.NoButton)
        self.assertFalse(self.ball._click.isActive())
        self.send_mouse(QEvent.MouseButtonPress, QPoint(33, 33), Qt.LeftButton, Qt.LeftButton)
        self.send_mouse(QEvent.MouseMove, QPoint(93, 73), Qt.NoButton, Qt.LeftButton)
        self.send_mouse(QEvent.MouseButtonRelease, QPoint(33, 33), Qt.LeftButton, Qt.NoButton)
        self.assertEqual(log, ["restore", (140, 160)])
        self.assertFalse(self.ball._click.isActive())

    def test_disabled_click_and_status_transitions(self):
        self.ball.configure([("无热键", "")], "Mouse5", False, True)
        self.click()
        self.assertFalse(self.ball._click.isActive())
        for state, label in (("idle", "已停止"), ("waiting", "待松键"), ("switching", "切换中"),
                             ("stopping", "停止中"), ("error", "异常")):
            self.ball.set_status(state, "无热键", "", 0, "", "测试消息")
            self.assertIn(label, self.ball._details.status.text())
            self.assertEqual(self.ball._details.note.text(), "测试消息")
            self.assertEqual(self.ball._details.key.text(), "未绑定")
            self.assertFalse(self.ball.grab().isNull())

    def test_positions_clamped_to_available_monitor(self):
        area = QRect(-1920, 0, 1920, 1040)
        self.assertEqual(_bounded(QPoint(100, 9999), area, self.ball), QPoint(-68, 972))
        self.ball.show_at((99999, -99999))
        self.ball._show_details(True)
        self.app.processEvents()
        screen = self.app.primaryScreen().availableGeometry()
        self.assertTrue(screen.contains(self.ball.geometry()))
        self.assertTrue(screen.contains(self.ball._details.geometry()))

    def test_lock_discards_drag_but_preserves_click_and_menu(self):
        settings = default_settings()
        settings.ball_locked = True
        self.ball.apply_settings(settings)
        positions = []
        self.ball.position_changed.connect(lambda x, y: positions.append((x, y)))
        origin = self.ball.pos()
        self.send_mouse(QEvent.MouseButtonPress, QPoint(33, 33), Qt.LeftButton, Qt.LeftButton)
        self.send_mouse(QEvent.MouseMove, QPoint(93, 73), Qt.NoButton, Qt.LeftButton)
        self.send_mouse(QEvent.MouseButtonRelease, QPoint(93, 73), Qt.LeftButton, Qt.NoButton)
        self.assertEqual(self.ball.pos(), origin)
        self.assertEqual(positions, [])
        self.assertFalse(self.ball._click.isActive())
        self.click()
        self.assertTrue(self.ball._click.isActive())
        self.click(Qt.RightButton)
        self.assertTrue(self.ball._details.isVisible())

    def test_passthrough_disables_pointer_actions_and_restores_window_flags(self):
        settings = default_settings()
        settings.ball_passthrough = True
        self.click()
        self.ball._show_details()
        pos = self.ball.pos()
        self.ball.apply_settings(settings)
        self.assertTrue(self.ball.isVisible())
        self.assertEqual(self.ball.pos(), pos)
        self.assertFalse(self.ball._click.isActive())
        self.assertTrue(self.ball.windowFlags() & Qt.WindowTransparentForInput)
        self.assertTrue(self.ball.windowFlags() & Qt.WindowDoesNotAcceptFocus)
        self.click()
        self.click(Qt.RightButton)
        self.assertFalse(self.ball._details.isVisible())
        self.assertFalse(self.ball._click.isActive())
        settings.float_key = ""
        self.ball.apply_settings(settings)
        self.assertFalse(self.ball.windowFlags() & Qt.WindowTransparentForInput)
        self.assertTrue(self.ball.isVisible())
        self.click(Qt.RightButton)
        self.assertTrue(self.ball._details.isVisible())

    def test_size_opacity_and_minimal_state_dot(self):
        settings = default_settings()
        settings.ball_opacity = 60
        for size in (36, 52, 96):
            settings.ball_size = size
            self.ball.apply_settings(settings)
            self.assertEqual(self.ball.width(), size)
            self.assertEqual(self.ball.height(), size)
            self.assertAlmostEqual(self.ball.windowOpacity(), 0.6, delta=0.01)
            self.assertFalse(self.ball.grab().isNull())
        settings.ball_minimal = True
        self.ball.apply_settings(settings)
        for state, color in (("idle", "#b5c7e2"), ("running", "#31e2ad"), ("error", "#ff8393")):
            self.ball.set_status(state, "语音", "Mouse5", 0, "", "")
            image = self.ball.grab().toImage()
            self.assertEqual(image.pixelColor(image.rect().center()).name(), color)
            self.assertEqual(image.pixelColor(image.width() // 2, 3).alpha(), 0)

    def test_mode_specific_menu_labels_and_status_updates(self):
        for mode, expected in (("单次执行", "执行一次"), ("按住执行", "试运行一次"),
                               ("按住映射", "点按一次"), ("开关循环", "启动当前配置")):
            self.ball.set_status("idle", "语音", "Mouse5", 100, "", "", mode)
            detail = self.ball._details
            self.assertIn(mode, detail.note.text())
            self.assertEqual("100 ms" in detail.note.text(), mode != "按住映射")
            self.assertEqual(detail.toggle.text(), expected)
        self.ball.set_status("running", "语音", "Mouse5", 100, "", "", "按住映射")
        self.assertEqual(detail.toggle.text(), "停止全部")


if __name__ == "__main__":
    unittest.main()

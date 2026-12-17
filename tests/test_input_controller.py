import threading
import unittest

from macro_core import Action
from input_controller import InputController


class FakeKeyboard:
    def __init__(self):
        self.events = []

    def press(self, key):
        self.events.append(("press", key))

    def release(self, key):
        self.events.append(("release", key))

    def type(self, value):
        self.events.append(("type", value))


class InputControllerTests(unittest.TestCase):
    def make_controller(self):
        controller = InputController.__new__(InputController)
        controller.keyboard = FakeKeyboard()
        controller.mouse = None
        controller._held_keys = {}
        controller._held_lock = threading.RLock()
        return controller

    def test_held_key_is_pressed_once_and_released_on_cleanup(self):
        controller = self.make_controller()
        controller.execute(Action("hold", "a"))
        controller.execute(Action("hold", "a"))
        controller.execute(Action("key", "a"))
        controller.execute(Action("key", "b"))
        controller.release_all()
        controller.release_all()

        self.assertEqual(
            controller.keyboard.events,
            [("press", "a"), ("press", "b"), ("release", "b"), ("release", "a")],
        )

    def test_release_order_is_reverse_of_hold_order(self):
        controller = self.make_controller()
        controller.execute(Action("hold", "ctrl+a"))
        controller.release_all()
        self.assertEqual(
            controller.keyboard.events,
            [("press", controller._key("ctrl")), ("press", "a"), ("release", "a"), ("release", controller._key("ctrl"))],
        )

    def test_mapped_keys_survive_sequence_cleanup_and_other_trigger_release(self):
        controller = self.make_controller()
        ctrl = controller._key("ctrl")
        controller.press_mapping("Mouse4", "ctrl+v")
        controller.press_mapping("Mouse4", "ctrl+v")
        controller.press_mapping("Mouse5", "v")
        controller.execute(Action("hold", "v"))
        controller.execute(Action("key", "v+m"))
        controller.release_all()
        controller.release_mapping("unrelated")
        controller.release_mapping("Mouse4")
        controller.release_mapping("Mouse4")
        self.assertEqual(controller.keyboard.events, [
            ("press", ctrl), ("press", "v"), ("press", "m"),
            ("release", "m"), ("release", ctrl),
        ])
        controller.release_mapping("Mouse5")
        self.assertEqual(controller.keyboard.events[-1], ("release", "v"))

    def test_release_mappings_leaves_sequence_keys_held(self):
        controller = self.make_controller()
        controller.execute(Action("hold", "w"))
        controller.press_mapping("Mouse4", "w+a")
        controller.press_mapping("Mouse5", "a+b")
        controller.release_mappings()
        controller.release_mappings()
        controller.release_all()
        self.assertEqual(controller.keyboard.events, [
            ("press", "w"), ("press", "a"), ("press", "b"),
            ("release", "b"), ("release", "a"), ("release", "w"),
        ])

    def test_text_must_not_silently_release_a_mapped_key(self):
        controller = self.make_controller()
        controller.press_mapping("Mouse5", "v")
        with self.assertRaisesRegex(RuntimeError, "松开按住映射"):
            controller.execute(Action("text", "voice"))
        controller.release_mappings()
        controller.execute(Action("text", "voice"))
        self.assertEqual(controller.keyboard.events, [
            ("press", "v"), ("release", "v"), ("type", "voice"),
        ])

    def test_partial_press_failure_rolls_back_only_new_claims(self):
        controller = self.make_controller()
        controller.execute(Action("hold", "w"))
        press = controller.keyboard.press

        def fail_press(key):
            if key == "b":
                raise RuntimeError("按下失败")
            press(key)

        controller.keyboard.press = fail_press
        with self.assertRaisesRegex(RuntimeError, "按下失败"):
            controller.press_mapping("Mouse4", "w+a+b")
        controller.release_all()
        self.assertEqual(controller.keyboard.events, [
            ("press", "w"), ("press", "a"), ("release", "a"), ("release", "w"),
        ])

    def test_failed_tap_releases_modifier_before_retrying(self):
        controller = self.make_controller()
        ctrl = controller._key("ctrl")
        release = controller.keyboard.release

        def fail_first(key):
            release(key)
            if key == "a":
                controller.keyboard.release = release
                raise RuntimeError("模拟失败")

        controller.keyboard.release = fail_first
        controller.execute(Action("key", "ctrl+a"))
        controller.release_all()
        self.assertEqual(controller.keyboard.events, [
            ("press", ctrl), ("press", "a"), ("release", "a"),
            ("release", ctrl), ("release", "a"),
        ])

    def test_persistent_release_failure_is_reported_and_can_be_retried(self):
        controller = self.make_controller()
        release = controller.keyboard.release

        def fail_release(key):
            release(key)
            if key == "v":
                raise RuntimeError("模拟失败")

        controller.keyboard.release = fail_release
        controller.press_mapping("Mouse4", "a+v")
        with self.assertRaisesRegex(RuntimeError, "无法释放按键：v"):
            controller.release_mapping("Mouse4")
        controller.release_all()
        self.assertEqual(controller.keyboard.events, [
            ("press", "a"), ("press", "v"), ("release", "v"),
            ("release", "a"), ("release", "v"),
        ])
        controller.keyboard.release = release
        controller.release_mappings()
        self.assertEqual(controller.keyboard.events[-1], ("release", "v"))
        self.assertEqual(controller._held_keys, {})


if __name__ == "__main__":
    unittest.main()

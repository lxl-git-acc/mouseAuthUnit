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


if __name__ == "__main__":
    unittest.main()

import threading
import time
import unittest

from macro_core import Action, MacroEngine, SequenceError, find_reserved_keys, parse_sequence


class ParseSequenceTests(unittest.TestCase):
    def test_parses_supported_actions(self):
        actions = parse_sequence(
            """# comment
            a
            ctrl+c
            回车
            mouse:left
            等待:250
            持续:shift
            text:你好, world
            """
        )
        self.assertEqual(
            actions,
            [
                Action("key", "a"),
                Action("key", "ctrl+c"),
                Action("key", "enter"),
                Action("mouse", "left"),
                Action("wait", 250),
                Action("hold", "shift"),
                Action("text", "你好, world"),
            ],
        )

    def test_rejects_unknown_key(self):
        with self.assertRaisesRegex(SequenceError, "不支持的按键"):
            parse_sequence("not-a-key")

    def test_rejects_empty_sequence(self):
        with self.assertRaisesRegex(SequenceError, "至少填写"):
            parse_sequence("\n# only a comment")

    def test_finds_reserved_keys_inside_chord(self):
        actions = [Action("key", "ctrl+f8"), Action("hold", "f12")]
        self.assertEqual(find_reserved_keys(actions, {"f8", "f12"}), {"f8", "f12"})

    def test_rejects_invalid_hold_key(self):
        with self.assertRaisesRegex(SequenceError, "不支持的按键"):
            parse_sequence("hold:not-a-key")


class MacroEngineTests(unittest.TestCase):
    def test_engine_is_restartable_from_finished_callback(self):
        callback_saw_stopped = threading.Event()
        engine = None

        def finished(_error):
            if not engine.running:
                callback_saw_stopped.set()

        engine = MacroEngine(lambda action: (_ for _ in ()).throw(RuntimeError("done")), finished)
        engine.start([Action("key", "a")], 0)
        self.assertTrue(callback_saw_stopped.wait(1))

    def test_runs_in_order_and_stops(self):
        seen: list[Action] = []
        reached = threading.Event()

        def execute(action: Action):
            seen.append(action)
            if len(seen) >= 3:
                reached.set()

        engine = MacroEngine(execute)
        engine.start([Action("key", "a"), Action("key", "b")], 1)
        self.assertTrue(reached.wait(1))
        engine.stop()
        engine.wait(1)
        self.assertGreaterEqual(len(seen), 3)
        self.assertEqual(seen[:3], [Action("key", "a"), Action("key", "b"), Action("key", "a")])
        self.assertFalse(engine.running)

    def test_wait_action_is_interruptible(self):
        engine = MacroEngine(lambda action: None)
        engine.start([Action("wait", 10_000)], 0)
        started = time.monotonic()
        engine.stop()
        engine.wait(0.5)
        self.assertLess(time.monotonic() - started, 0.5)
        self.assertFalse(engine.running)


if __name__ == "__main__":
    unittest.main()

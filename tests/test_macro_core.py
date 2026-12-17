import threading
import time
import unittest
from unittest.mock import patch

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
    def test_once_skips_only_the_last_implicit_delay(self):
        seen = []
        actions = [Action("key", "a"), Action("wait", 250), Action("key", "b")]
        engine = MacroEngine(seen.append)
        with patch.object(engine._stop_event, "wait", return_value=False) as wait:
            self.assertTrue(engine.start(actions, 100, once=True))
            engine.wait(1)
            self.assertFalse(engine.running)
            self.assertEqual(seen, [actions[0], actions[2]])
            self.assertEqual([c.args[0] for c in wait.call_args_list], [0.1, 0.25])

    def test_once_honors_explicit_final_wait(self):
        engine = MacroEngine(lambda _: None)
        with patch.object(engine._stop_event, "wait", return_value=False) as wait:
            engine.start([Action("hold", "w"), Action("wait", 500)], 0, once=True)
            engine.wait(1)
            wait.assert_called_once_with(0.5)

    def test_long_text_is_interruptible(self):
        seen = []

        def stop_after_chunk(action):
            seen.append(action)
            engine.stop()

        value = "文字" * 500
        engine = MacroEngine(stop_after_chunk)
        engine.start([Action("text", value), Action("key", "a")], 0, once=True)
        engine.wait(1)
        self.assertEqual(len(seen), 1)
        self.assertTrue(value.startswith(seen[0].value))
        self.assertLess(len(seen[0].value), len(value))

    def test_chunking_preserves_text_and_action_delay(self):
        seen = []
        value = "中文及空格 hello " * 5
        engine = MacroEngine(seen.append)
        with patch.object(engine._stop_event, "wait", return_value=False) as wait:
            engine.start([Action("text", value), Action("key", "a")], 200, once=True)
            engine.wait(1)
            wait.assert_called_once_with(0.2)
        self.assertEqual("".join(a.value for a in seen if a.kind == "text"), value)
        self.assertEqual(seen[-1], Action("key", "a"))

    def test_zero_delay_loop_yields_even_for_wait_only_sequence(self):
        for action in (Action("wait", 0), Action("hold", "w")):
            engine = MacroEngine(lambda _: None)
            with patch.object(engine._stop_event, "wait", side_effect=lambda _: engine.stop()) as wait:
                engine.start([action], 0)
                engine.wait(1)
                wait.assert_called_once()
                self.assertGreater(wait.call_args.args[0], 0)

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

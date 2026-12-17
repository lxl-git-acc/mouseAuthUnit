"""Synthetic hook events only. No system hotkeys or input devices are used."""

import ctypes
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

from hotkeys import HotkeyManager, normalize_hotkey, probe_hotkey


class BindingTests(unittest.TestCase):
    def test_normalizes_recorded_and_legacy_shortcuts(self):
        for raw, expected in (
            ("  ", ""), ("f8", "F8"), ("F24", "F24"),
            ("shift + Alt + control + k", "Ctrl+Alt+Shift+K"),
            ("ctrl+Alt+1", "Ctrl+Alt+1"), ("ctrl+page_up", "Ctrl+PageUp"),
            ("scroll_lock", "ScrollLock"), ("Pause", "Pause"),
            ("mouse4", "Mouse4"), ("shift+mouse5", "Shift+Mouse5"),
        ):
            with self.subTest(raw=raw):
                self.assertEqual(normalize_hotkey(raw), expected)

    def test_rejects_unsafe_or_malformed_shortcuts(self):
        for raw in ("W", "Shift+1", "Win+R", "F25", "Mouse1", "Esc",
                    "Ctrl", "Shift++F3", "Ctrl+Ctrl+G", "Ctrl+Q+S", None):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                normalize_hotkey(raw)

    @patch("hotkeys.sys.platform", "win32")
    @patch("hotkeys.ctypes.WinDLL", create=True)
    def test_system_probe_is_temporary(self, win_dll):
        user32 = win_dll.return_value
        self.assertIsNone(probe_hotkey("ctrl+alt+1"))
        self.assertEqual(
            user32.method_calls,
            [call.RegisterHotKey(None, 0x4D48, 3, ord("1")),
             call.UnregisterHotKey(None, 0x4D48)],
        )

    @patch("hotkeys.sys.platform", "win32")
    @patch("hotkeys.ctypes.get_last_error", return_value=1409, create=True)
    @patch("hotkeys.ctypes.WinDLL", create=True)
    def test_probe_reports_conflict_without_unregistering_other_apps(self, win_dll, error):
        user32 = win_dll.return_value
        user32.RegisterHotKey.return_value = False
        self.assertIn("已被", probe_hotkey("F8"))
        error.assert_called_once()
        user32.UnregisterHotKey.assert_not_called()

    @patch("hotkeys.ctypes.WinDLL", create=True)
    def test_probe_skips_reserved_keys_side_buttons_and_empty_slots(self, win_dll):
        self.assertIsNone(probe_hotkey(""))
        self.assertIsNone(probe_hotkey("Ctrl+Mouse5"))
        self.assertIn("调试器", probe_hotkey("F12"))
        win_dll.assert_not_called()


class ManagerTests(unittest.TestCase):
    def setUp(self):
        self.commands = []
        self.captured = []
        self.hk = HotkeyManager(self.commands.append, self.captured.append)
        self.hk._keyboard = Mock()
        self.hk._mouse = Mock()
        self.hk.update({
            "A": "Ctrl+Alt+1", "B": "F8", "panic": "Pause",
            "toggle": "Mouse4", "float": "Shift+Mouse5", "unbound": "",
        }, True)

    def key(self, vk, down=True, flags=0, system=False):
        data = SimpleNamespace(vkCode=vk, flags=flags)
        msg = (0x104 if system else 0x100) + int(not down)
        self.hk._keyboard_filter(msg, data)

    def mouse(self, number, down=True, flags=0):
        data = SimpleNamespace(mouseData=(number - 3) << 16, flags=flags)
        self.hk._mouse_filter(0x20B if down else 0x20C, data)

    @patch("hotkeys.sys.platform", "win32")
    @patch("hotkeys._hook_installed", return_value=True)
    def test_listener_lifecycle_does_not_request_blanket_suppression(self, installed):
        package = SimpleNamespace(keyboard=Mock(), mouse=Mock())
        hk = HotkeyManager(self.commands.append, self.captured.append)
        with patch.dict("sys.modules", {"pynput": package}):
            self.assertFalse(hk.is_alive())
            hk.start()
            hk.start()
            self.assertTrue(hk.is_alive())
            installed.return_value = False
            self.assertFalse(hk.is_alive())
            hk.stop()
            hk.stop()
        for device, callback in ((package.keyboard, hk._keyboard_filter),
                                 (package.mouse, hk._mouse_filter)):
            device.Listener.assert_called_once_with(win32_event_filter=callback)
            listener = device.Listener.return_value
            listener.start.assert_called_once()
            listener.stop.assert_called_once()
            listener.join.assert_called_once()

    @patch("hotkeys.sys.platform", "win32")
    @patch("hotkeys.time.monotonic", side_effect=[1.0, 3.0])
    @patch("hotkeys._hook_installed", return_value=False)
    def test_startup_times_out_if_windows_never_installs_hooks(self, installed, clock):
        package = SimpleNamespace(keyboard=Mock(), mouse=Mock())
        hk = HotkeyManager(self.commands.append, self.captured.append)
        with patch.dict("sys.modules", {"pynput": package}):
            with self.assertRaisesRegex(RuntimeError, "未能启动"):
                hk.start()
        self.assertFalse(hk.is_alive())
        for listener in (package.keyboard.Listener.return_value, package.mouse.Listener.return_value):
            listener.wait.assert_not_called()
            listener.stop.assert_called_once()

    @unittest.skipUnless(sys.platform == "win32", "Windows-only pynput backend")
    def test_win32_callback_chain_uses_suppression_only_for_exclusive_events(self):
        from pynput import keyboard, mouse
        from pynput._util.win32 import SystemHook

        # Exercise the installed pynput callback chain without starting a
        # listener thread, installing a system hook or emitting real events.
        with patch("pynput.keyboard._win32.KeyTranslator"):
            self.hk._keyboard = keyboard.Listener(win32_event_filter=self.hk._keyboard_filter)
        self.hk._mouse = mouse.Listener(win32_event_filter=self.hk._mouse_filter)
        kb, ms = self.hk._keyboard, self.hk._mouse
        with (patch.object(SystemHook, "_SetWindowsHookEx", return_value=88),
              patch.object(SystemHook, "_UnhookWindowsHookEx", return_value=1),
              patch.object(SystemHook, "_CallNextHookEx", return_value=73)):
            for listener, data, down, up in (
                (kb, kb._KBDLLHOOKSTRUCT(vkCode=0x77), 0x100, 0x101),
                (ms, ms._MSLLHOOKSTRUCT(mouseData=1 << 16), 0x20B, 0x20C),
            ):
                addr = ctypes.addressof(data)
                with SystemHook(listener._EVENTS, listener._handler) as hook:
                    for exclusive, expected in ((True, 1), (False, 73)):
                        self.hk.update({"A": "F8", "B": "Mouse4"}, exclusive)
                        self.assertEqual(hook._handler(0, down, addr), expected)
                        self.assertEqual(hook._handler(0, up, addr), expected)
        self.assertEqual(self.commands, ["A", "A", "B", "B"])

    def test_exclusive_suppresses_only_trigger_press_repeats_and_release(self):
        self.key(0xA2)  # left Ctrl
        self.key(0xA5, system=True)  # right Alt
        self.key(ord("X"))
        self.hk._keyboard.suppress_event.assert_not_called()
        self.key(ord("1"), system=True)
        self.key(ord("1"), system=True)
        self.assertEqual(self.commands, ["A"])
        self.assertFalse(self.hk.released())
        self.key(0xA5, False, system=True)
        self.key(ord("1"), False)
        self.assertFalse(self.hk.released())
        self.key(0xA2, False)
        self.assertTrue(self.hk.released())
        self.assertEqual(self.hk._keyboard.suppress_event.call_count, 3)

    def test_autorepeat_does_not_trigger_on_late_modifiers(self):
        self.key(ord("1"))
        self.key(0xA2)
        self.key(0xA4)
        self.key(ord("1"))
        self.key(ord("1"), False)
        self.assertEqual(self.commands, [])
        self.hk._keyboard.suppress_event.assert_not_called()
        self.key(ord("1"))
        self.assertEqual(self.commands, ["A"])

    def test_other_modifiers_block_binding_but_not_single_panic(self):
        self.key(0xA0)  # Shift
        self.key(0x77)  # F8
        self.key(0x77, False)
        self.key(0x13)  # Pause
        self.key(0x13, False)
        self.key(0xA0, False)
        self.key(0x5B)  # Win
        self.key(0x77)
        self.key(0x77, False)
        self.key(0x03)  # Break
        self.assertEqual(self.commands, ["panic", "panic"])

    def test_injected_modifiers_and_input_do_not_trigger_or_change_physical_state(self):
        self.key(0xA2, flags=0x10)
        self.key(0x77, flags=0x02)
        self.key(0x13, flags=0x10)
        self.mouse(4, flags=1)
        self.mouse(4, flags=2)
        self.assertEqual(self.commands, [])
        self.hk._keyboard.suppress_event.assert_not_called()
        self.hk._mouse.suppress_event.assert_not_called()
        self.key(0x77)
        self.key(0x77, False, flags=0x10)
        self.assertEqual(self.commands, ["B"])
        self.assertFalse(self.hk.released())
        self.key(0x77, False)
        self.assertTrue(self.hk.released())

    def test_mouse_chord_tracks_both_physical_shift_keys(self):
        self.key(0xA0)
        self.key(0xA1)
        self.key(0xA0, False)
        self.mouse(5)
        self.key(0xA1, False)
        self.assertFalse(self.hk.released())
        self.mouse(5, False)
        self.mouse(4)
        self.mouse(4, False)
        self.hk._mouse_filter(0x201, SimpleNamespace(flags=0))  # left button
        self.assertTrue(self.hk.released())
        self.assertEqual(self.commands, ["float", "toggle"])
        self.assertEqual(self.hk._mouse.suppress_event.call_count, 4)

    def test_update_preserves_release_and_shared_mode_never_suppresses(self):
        self.key(0x77)
        self.hk.update({"C": "F8", "M": "Mouse4"}, False)
        self.key(0x77)
        self.key(0x77, False)
        self.assertEqual(self.hk._keyboard.suppress_event.call_count, 3)
        self.key(0x77)
        self.key(0x77, False)
        self.mouse(4)
        self.mouse(4, False)
        self.assertEqual(self.commands, ["B", "C", "M"])
        self.assertEqual(self.hk._keyboard.suppress_event.call_count, 3)
        self.hk._mouse.suppress_event.assert_not_called()

    def test_release_uses_original_command_even_after_rebinding(self):
        ups = []
        self.hk.on_release = ups.append
        self.mouse(4)
        self.mouse(4)
        self.key(0x77)
        self.key(0x77, False)
        self.assertTrue(self.hk.released("B"))
        self.assertFalse(self.hk.released("toggle"))
        self.hk.update({"new": "Mouse4"}, False)
        self.mouse(4, False, flags=1)
        self.mouse(4, False)
        self.mouse(4, False)
        self.assertEqual(self.commands, ["toggle", "B"])
        self.assertEqual(ups, ["B", "toggle"])
        self.assertTrue(self.hk.released())

    def test_modifier_release_notifies_even_after_primary_was_released(self):
        ups = []
        self.hk.on_release = ups.append
        self.key(0xA0)
        self.mouse(5)
        self.mouse(5, False)
        self.assertFalse(self.hk.released("float"))
        self.key(0xA0, False)
        self.assertTrue(self.hk.released("float"))
        self.assertEqual(ups, ["float", ""])

    @patch("hotkeys.time.monotonic")
    def test_pause_without_release_recovers(self, monotonic):
        monotonic.return_value = 1.0
        self.key(0x13)
        self.key(0x13)
        self.assertFalse(self.hk.released())
        monotonic.return_value = 1.2
        self.assertTrue(self.hk.released())
        self.key(0x13)
        self.assertEqual(self.commands, ["panic", "panic"])

    def test_recording_is_one_shot_and_consumes_shortcuts(self):
        self.hk.begin_capture()
        self.key(0xA2)
        self.key(0xA4)
        self.key(ord("1"))
        self.key(ord("1"))
        self.key(ord("1"), False)
        self.hk.begin_capture()
        self.mouse(5)
        self.mouse(5, False)
        self.hk.begin_capture()
        self.key(0x1B)
        self.key(0x1B, False)
        self.assertEqual(self.captured, ["Ctrl+Alt+1", "Ctrl+Alt+Mouse5", None])
        self.assertEqual(self.commands, [])
        self.hk.begin_capture()
        self.hk.cancel_capture()
        self.key(ord("1"))
        self.assertEqual(self.commands, ["A"])

    def test_invalid_updates_do_not_disable_existing_hotkeys(self):
        for bindings in ({"a": "F8", "b": "f8"}, {"a": "Ctrl+Pause", "panic": "Pause"}):
            with self.assertRaises(ValueError):
                self.hk.update(bindings, False)
        self.key(0x77)
        self.assertEqual(self.commands, ["B"])


if __name__ == "__main__":
    unittest.main()

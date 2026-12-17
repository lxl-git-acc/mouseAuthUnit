import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from profiles import (
    Profile, Settings, bindings, config_path, default_settings, load_config, load_position,
    next_hotkey, save_config, save_position, validate, validate_bindings,
)


class ProfileValidationTests(unittest.TestCase):
    def test_mapping_is_one_key_or_chord_and_needs_a_releasable_trigger(self):
        p = Profile("按住", "Mouse5", sequence="ctrl+v", mode="hold")
        s = Settings([p], p.name)
        validate(s)
        for source in ("mouse:left", "wait:1", "text:x", "hold:w", "v\ng"):
            p.sequence = source
            with self.subTest(source=source), self.assertRaisesRegex(ValueError, "按住映射"):
                validate(s)
        p.sequence, p.hotkey, s.panic_key = "v", "Pause", "F9"
        for mode in ("hold", "repeat"):
            p.mode = mode
            with self.assertRaisesRegex(ValueError, "Pause"):
                validate(s)

    def test_one_shot_has_no_cross_loop_conflicts(self):
        p = Profile("A", "Ctrl+Alt+1", sequence="1\nhold:ctrl+alt", mode="once")
        s = Settings([p], "A")
        validate(s)
        p.mode = "repeat"
        with self.assertRaisesRegex(ValueError, "冲突"):
            validate(s)

    def test_optional_bindings_and_assignment_after_ten(self):
        settings = default_settings()
        self.assertEqual(bindings(settings), {
            "panic": "Pause", "float": "Ctrl+Alt+M", "profile:默认配置": "Ctrl+Alt+1",
        })
        settings.current_key = "Alt+Ctrl+2"
        for digit in "34567890":
            key = next_hotkey(settings)
            self.assertEqual(key, "Ctrl+Alt+" + digit)
            settings.profiles.append(Profile(digit, key))
        self.assertEqual(next_hotkey(settings), "")
        settings.profiles.extend([Profile("额外 1"), Profile("额外 2")])
        self.assertNotIn("profile:额外 1", bindings(settings))
        self.assertEqual(bindings(settings)["current"], "Ctrl+Alt+2")

    def test_cross_role_conflicts_and_empty_panic_are_rejected(self):
        for key in ("Alt+Ctrl+1", "CTRL+alt+m", "Pause", "Shift+Pause"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                settings = default_settings()
                settings.current_key = key
                validate_bindings(settings)
        settings = default_settings()
        settings.panic_key = ""
        with self.assertRaisesRegex(ValueError, "紧急停止"):
            validate_bindings(settings)

    def test_allow_distinct_modified_hotkeys_on_same_key(self):
        settings = Settings([Profile("A", "F9"), Profile("B", "Alt+F9")], "A",
                            panic_key="Ctrl+F9", current_key="Mouse5")
        self.assertEqual(bindings(settings)["profile:B"], "Alt+F9")
        validate(settings)

    def test_partial_chords_and_text_are_allowed(self):
        profile = Profile("A", "Ctrl+Alt+1", sequence="1\nctrl+1\nalt+1\ntext:Ctrl+Alt+1")
        settings = Settings([profile], "A")
        actions, interval = validate(settings)["A"]
        self.assertEqual((len(actions), interval), (4, 200))

    def test_reject_chords_formed_by_holds_and_across_loops(self):
        for source in ("ctrl+alt+1", "hold:ctrl+alt+1", "hold:alt\nctrl+1",
                       "1\nhold:ctrl_l+alt_r", "持续:ctrl\n持续:alt\n1"):
            with self.subTest(source=source), self.assertRaisesRegex(ValueError, r"Ctrl\+Alt\+1"):
                settings = default_settings()
                settings.profiles.append(Profile("B", sequence=source))
                validate(settings)

    def test_reject_special_keys_and_reserved_standalone_keys(self):
        for source in ("ctrl+scroll_lock", "hold:f12", "ctrl+f12", "ctrl+page_up"):
            with self.subTest(source=source), self.assertRaisesRegex(ValueError, "冲突"):
                settings = Settings([Profile("A", "ScrollLock", sequence=source)], "A",
                                    panic_key="F12", current_key="Ctrl+PageUp")
                validate(settings)

    def test_separate_validation_when_editing(self):
        settings = default_settings()
        settings.profiles.append(Profile("B", sequence=""))
        validate_bindings(settings)
        with self.assertRaisesRegex(ValueError, "配置“B”"):
            validate(settings)
        settings.profiles[-1] = Profile("B", interval_ms=3_600_001)
        with self.assertRaisesRegex(ValueError, "动作间隔"):
            validate(settings)
        settings.profiles[-1] = Profile("默认配置")
        with self.assertRaisesRegex(ValueError, "名称"):
            validate(settings)


class ProfileStorageTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        env = patch.dict(os.environ, APPDATA=temp.name)
        env.start()
        self.addCleanup(env.stop)
        self.path = Path(temp.name) / "MouseMacroTool" / "config.json"
        self.assertEqual(self.path, config_path())
        self.path.parent.mkdir()

    def write(self, data):
        self.path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def test_fresh_start_and_single_profile_migration(self):
        self.assertEqual(load_config(), default_settings())
        self.assertFalse(self.path.exists())
        self.write({"hotkey": "f8", "interval_ms": "45", "sequence": "持续:w"})
        before = self.path.read_bytes()
        migrated = load_config()
        self.assertEqual(migrated.profiles, [Profile("默认配置", "F8", 45, "持续:w")])
        self.assertEqual(migrated.panic_key, "F12")
        self.assertFalse(migrated.exclusive)
        self.assertEqual(self.path.read_bytes(), before)
        save_config(migrated)
        data = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(data["version"], 4)
        self.assertNotIn("load_warning", data)
        self.assertEqual(load_config(), migrated)

    def test_v2_keeps_all_profiles_selection_and_legacy_emergency(self):
        self.write({"version": 2, "active_profile": "B", "profiles": [
            {"name": "A", "hotkey": "F1", "sequence": "ctrl+alt+m"},
            {"name": "B", "hotkey": "F11", "sequence": "mouse:right"},
        ]})
        settings = load_config()
        self.assertEqual(settings.active_profile, "B")
        self.assertEqual(bindings(settings), {"panic": "F12", "profile:A": "F1", "profile:B": "F11"})
        validate(settings)

    def test_v3_keeps_toggle_and_preferences_then_v4_roundtrips(self):
        self.write({"version": 3, "panic_key": "F10", "current_key": "Mouse4",
                    "exclusive": False, "theme": "dark", "click_toggle": True,
                    "profiles": [{"name": "A", "sequence": "v", "hotkey": "F8"}]})
        original = self.path.read_bytes()
        s = load_config()
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(s, Settings([Profile("A", "F8", 200, "v", "toggle")], "A",
                                     panic_key="F10", current_key="Mouse4", exclusive=False,
                                     theme="dark", click_toggle=True))
        s.profiles[0].mode = "hold"
        s.ball_size, s.ball_opacity = 51, 43
        s.ball_minimal = s.ball_passthrough = s.ball_locked = s.sound = True
        save_config(s)
        self.assertEqual(load_config(), s)

    def test_invalid_overlay_or_mode_cannot_activate_on_load(self):
        s = default_settings()
        s.ball_passthrough = True
        s.float_key = ""
        with self.assertRaisesRegex(ValueError, "穿透"):
            validate(s)
        s.float_key = "F9"
        save_config(s)
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        self.write(dict(raw, float_key="Pause"))
        recovered = load_config()
        self.assertFalse(recovered.ball_passthrough)
        self.assertIn("穿透", recovered.load_warning)
        for attr, value in (("ball_size", 0), ("ball_opacity", 101), ("sound", "1")):
            self.write({**raw, attr: value})
            with self.assertRaises(ValueError):
                load_config()
        raw["profiles"][0]["mode"] = "broken"
        self.write(raw)
        with self.assertRaisesRegex(ValueError, "模式"):
            load_config()

    def test_v4_roundtrip_and_position_are_independent(self):
        settings = Settings([Profile(f"方案 {n}") for n in range(15)], "方案 14",
                            panic_key="Mouse5", current_key="Mouse4", theme="dark", click_toggle=True)
        save_config(settings)
        self.assertEqual(load_config(), settings)
        original = self.path.read_bytes()
        settings.profiles[3].sequence = "text:尚未保存"
        self.assertIsNone(load_position())
        save_position(-402, 13)
        self.assertEqual(load_position(), (-402, 13))
        self.path.with_name("ui.json").write_text('{"x":1,"y":"2"}', encoding="utf-8")
        self.assertIsNone(load_position())
        self.assertEqual(self.path.read_bytes(), original)

    def test_conflicts_during_load_keep_actions_and_raise_warning(self):
        self.write({"version": 3, "profiles": [
            {"name": "A", "hotkey": "F8", "sequence": "a"},
            {"name": "A", "hotkey": "f8", "sequence": "b"},
            {"name": "C", "hotkey": "Alt+Pause", "sequence": "c"},
        ]})
        settings = load_config()
        self.assertEqual([p.name for p in settings.profiles], ["A", "A 2", "C"])
        self.assertEqual([p.sequence for p in settings.profiles], ["a", "b", "c"])
        self.assertEqual([p.hotkey for p in settings.profiles], ["F8", "", ""])
        self.assertIn("F8", settings.load_warning)
        self.assertIn("Pause", settings.load_warning)
        validate(settings)

    def test_malformed_or_unknown_files_are_not_replaced(self):
        for text in ("{", "null", "[]", '{"version":50}', '{"profiles":[null]}'):
            with self.subTest(text=text):
                self.path.write_text(text, encoding="utf-8")
                with self.assertRaises(ValueError):
                    load_config()
                self.assertEqual(self.path.read_text(encoding="utf-8"), text)

    def test_failed_validation_or_replace_preserves_previous_file(self):
        settings = default_settings()
        save_config(settings, self.path)
        previous = self.path.read_bytes()
        settings.panic_key = ""
        with self.assertRaises(ValueError):
            save_config(settings, self.path)
        self.assertEqual(self.path.read_bytes(), previous)
        settings.panic_key = "F9"
        with patch.object(Path, "replace", side_effect=OSError), self.assertRaises(OSError):
            save_config(settings, self.path)
        self.assertEqual(self.path.read_bytes(), previous)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])


if __name__ == "__main__":
    unittest.main()

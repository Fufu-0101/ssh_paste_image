import unittest

import main


class ConfigTests(unittest.TestCase):
    def test_merge_dict_keeps_defaults(self):
        merged = main._merge_dict(
            main.DEFAULT_CONFIG,
            {
                "remote": {"host": "10.0.0.8"},
                "general": {"auto_start": True},
            },
        )

        self.assertEqual(merged["remote"]["host"], "10.0.0.8")
        self.assertEqual(merged["remote"]["port"], 22)
        self.assertEqual(merged["image"]["remote_dir"], "~/clipboard_images/")
        self.assertTrue(merged["general"]["auto_start"])


class HotkeyTests(unittest.TestCase):
    def test_normalize_hotkey(self):
        self.assertEqual(main.normalize_hotkey(" Ctrl + Shift + V "), "ctrl+shift+v")
        self.assertEqual(main.to_pynput_hotkey("ctrl+shift+v"), "<ctrl>+<shift>+v")

    def test_invalid_hotkey_without_primary_key(self):
        with self.assertRaises(ValueError):
            main.normalize_hotkey("ctrl+shift")

    def test_invalid_hotkey_without_modifier(self):
        with self.assertRaises(ValueError):
            main.normalize_hotkey("v")


class RemotePathTests(unittest.TestCase):
    def test_resolve_remote_dir_expands_home(self):
        self.assertEqual(
            main.resolve_remote_dir("~/clipboard_images/", "/Users/demo"),
            "/Users/demo/clipboard_images",
        )

    def test_resolve_remote_dir_uses_home_for_relative_paths(self):
        self.assertEqual(
            main.resolve_remote_dir("clipboard_images", "/Users/demo"),
            "/Users/demo/clipboard_images",
        )

    def test_resolve_remote_dir_preserves_absolute_paths(self):
        self.assertEqual(
            main.resolve_remote_dir("/tmp/clipboard_images", "/Users/demo"),
            "/tmp/clipboard_images",
        )


if __name__ == "__main__":
    unittest.main()

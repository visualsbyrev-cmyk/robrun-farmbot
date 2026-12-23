"""Keybinds (a friend's game used F to interact), the harvest-started check, and the settings checks."""
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

FRAMES = os.path.join(HERE, "tests", "fixtures", "keys")  # local-only frames (not in the public repo)


class TestPlayerKeys(unittest.TestCase):
    def setUp(self):
        import farm
        self.farm = farm
        self.saved = dict(farm.KEYMAP)

    def tearDown(self):
        self.farm.KEYMAP.clear()
        self.farm.KEYMAP.update(self.saved)

    def test_defaults_unchanged(self):
        pk = self.farm.player_keys
        self.assertEqual(pk("w"), "w")
        self.assertEqual(pk("w+a"), "w+a")
        self.assertEqual(pk("interact"), "e")
        self.assertEqual(pk("inventory"), "tab")
        self.assertEqual(pk("transfer"), "ctrl")
        self.assertEqual(pk("run+w"), "shift+w")
        self.assertEqual(pk("esc"), "esc")  # not a keybind: passes through

    def test_remapped(self):
        self.farm.KEYMAP.update({"interact": "f", "w": "z", "a": "q", "d": "d", "s": "s", "inventory": "i"})
        pk = self.farm.player_keys
        self.assertEqual(pk("interact"), "f")
        self.assertEqual(pk("w+a"), "z+q")
        self.assertEqual(pk("w+d"), "z+d")
        self.assertEqual(pk("inventory"), "i")
        self.assertEqual(pk("esc"), "esc")

    def test_no_hardcoded_game_keys_left(self):
        # every key press must go through the keymap: no literal e/tab/ctrl or WASD outside KEYMAP
        src = open(os.path.join(HERE, "farm.py"), encoding="utf-8").read()
        for bad in ('keys="e"', 'keys="tab"', 'modifiers="ctrl"'):
            self.assertNotIn(bad, src)


class TestSettings(unittest.TestCase):
    def setUp(self):
        import app
        self.app = app
        self.tmp = tempfile.mkdtemp()
        self.old = app.SETTINGS
        app.SETTINGS = os.path.join(self.tmp, "settings.json")

    def tearDown(self):
        self.app.SETTINGS = self.old

    def test_valid_key(self):
        v = self.app.valid_key
        for ok, want in [("F", "f"), ("tab", "tab"), ("Ctrl", "ctrl"), ("f12", "f12"), ("1", "1"), ("space", "space")]:
            self.assertEqual(v(ok), want)
        for bad in ("", "+", " ", "esc", "escape", "mouse4", "ab", "f25"):
            self.assertIsNone(v(bad), bad)

    def test_first_start_needs_keys(self):
        self.assertFalse(self.app.load_settings()["keys_set"])
        s = self.app.save_settings({"key_interact": "F", "key_inventory": "nonsense", "keys_set": True})
        self.assertEqual(s["key_interact"], "f")
        self.assertEqual(s["key_inventory"], "tab")  # invalid: kept the old value
        self.assertTrue(s["keys_set"])
        args = self.app.bot_args(s)
        self.assertEqual(args[args.index("--key-interact") + 1], "f")
        self.assertEqual(args[args.index("--key-forward") + 1], "w")

    def test_overlay_custom_spot(self):
        s = self.app.save_settings({"overlay_pos": "custom", "overlay_x": 1500, "overlay_y": -20})
        self.assertEqual((s["overlay_pos"], s["overlay_x"], s["overlay_y"]), ("custom", 1000, 0))
        s = self.app.save_settings({"overlay_pos": "somewhere"})
        self.assertEqual(s["overlay_pos"], "custom")  # unknown spot: unchanged

    def test_bot_accepts_every_key_option(self):
        # the app's --key-* options must all exist in farm.py's argument parser
        src = open(os.path.join(HERE, "farm.py"), encoding="utf-8").read()
        s = self.app.load_settings()
        for opt in self.app.bot_args(s)[::2]:
            if opt.startswith("--key-"):
                self.assertIn(f'"{opt}"', src)


@unittest.skipUnless(os.path.isdir(FRAMES), "local frames not present")
class TestHarvestBar(unittest.TestCase):
    """harvest_bar(): the game's HARVEST progress label shows only while a harvest really runs."""

    def score(self, name):
        import cv2
        import farm_bot
        return farm_bot.harvest_bar(cv2.imread(os.path.join(FRAMES, name)))

    def test_real_harvest(self):
        import farm_bot
        for f in os.listdir(FRAMES):
            if f.startswith("real_"):
                self.assertGreaterEqual(self.score(f), farm_bot.HARVEST_BAR_MIN, f)

    def test_key_did_nothing(self):
        import farm_bot
        for f in os.listdir(FRAMES):
            if f.startswith("none_"):
                self.assertLess(self.score(f), farm_bot.HARVEST_BAR_MIN, f)


if __name__ == "__main__":
    unittest.main()

"""House safes is a switch now: who had recorded a way keeps using the house, nobody else is sent outside."""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app  # noqa: E402


class TestHouseSafesSetting(unittest.TestCase):
    def after_update(self, settings, learned):
        with tempfile.TemporaryDirectory() as tmp:
            s, l = os.path.join(tmp, "settings.json"), os.path.join(tmp, "learned.json")
            for p, v in ((s, settings), (l, learned)):
                if v is not None:
                    with open(p, "w") as f:
                        f.write(v if isinstance(v, str) else json.dumps(v, indent=1))
            with mock.patch.multiple(app, SETTINGS=s, LEARNED=l):
                app.keep_house_safes()
                first = app.load_settings()["house_safes"]
                app.save_settings({"house_safes": not first})
                app.keep_house_safes()  # the player's own choice stays
                self.assertEqual(app.load_settings()["house_safes"], not first)
            return first

    def test_who_keeps_using_the_house(self):
        way = {"storage_route": [{"walk": [1, 2]}]}
        self.assertTrue(self.after_update({"keys_set": True}, way))
        self.assertTrue(self.after_update({"use_other_storage": True}, way))
        self.assertFalse(self.after_update({"use_other_storage": False}, way))     # switched off
        self.assertFalse(self.after_update({"use_other_storage": True}, {"storage_route": []}))
        self.assertFalse(self.after_update({"use_other_storage": True}, {}))       # never set it up
        self.assertFalse(self.after_update({"use_other_storage": True}, None))
        self.assertFalse(self.after_update({"use_other_storage": True}, "broken"))
        self.assertFalse(self.after_update(None, None))                            # new player
        self.assertFalse(self.after_update("broken", way))

    def test_the_bot_only_leaves_when_its_on(self):
        s = dict(app.DEFAULTS)
        self.assertIn("--grow-room-only", app.bot_args(s))
        self.assertNotIn("--grow-room-only", app.bot_args({**s, "house_safes": True}))

    def test_out_of_the_bedroom_only_when_its_on(self):
        s = dict(app.DEFAULTS)
        self.assertNotIn("--bedroom-walk", app.bot_args(s))
        self.assertIn("--bedroom-walk", app.bot_args({**s, "bedroom_walk": True}))


if __name__ == "__main__":
    unittest.main()

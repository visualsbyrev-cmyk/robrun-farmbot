"""Base tab > Forget my base (new wipe, moved): nothing of the old base may be left for the bot to walk to."""
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app  # noqa: E402


class TestForgetBase(unittest.TestCase):
    def test_tables_timing_and_safe_all_go(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("learned.json", "schedule.json", "settings.json"):
                with open(os.path.join(tmp, name), "w") as f:
                    f.write("{}")
            with mock.patch.multiple(app, HERE=tmp, LEARNED=os.path.join(tmp, "learned.json")):
                app.forget_base()
                self.assertEqual(sorted(os.listdir(tmp)), ["learned.json.bak", "schedule.json.bak", "settings.json"])
                app.forget_base()  # nothing learned yet: fine too


if __name__ == "__main__":
    unittest.main()

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch

from fc_manager.app import Desktop
from fc_manager.coach import TRAITS, save_preferences
from fc_manager.coach_ui import CoachPage, EMPTY
from fc_manager.profiles import FLAGS, Profiles, _load


class ProfileDataTests(TestCase):
    def test_invalid_profiles_are_rejected(self):
        path = Path(self.enterContext(TemporaryDirectory())) / "profiles.json"
        settings = dict.fromkeys(FLAGS, False)
        settings.update(target=4200, minimum=3000, limit=10, rows=[[]] * 7, cp=350)
        for bad in (
            {"cp": 10},
            {"parking": "false"},
            {"target": True},
            {"token": "secret"},
            {"rows": [[]] * 4},
            {"rows": [[99999]] * 7},
        ):
            with self.subTest(bad=bad):
                path.write_text(json.dumps({"active": "A", "profiles": {"A": {**settings, **bad}}}))
                with self.assertRaises(ValueError):
                    _load(path)


@skipUnless(os.environ.get("DISPLAY") or os.name == "nt", "graphical desktop required")
class ProfileTests(TestCase):
    def setUp(self):
        import tkinter as tk

        self.data = Path(self.enterContext(TemporaryDirectory()))
        self.root = tk.Tk()
        self.addCleanup(self.root.destroy)
        self.rows = [[] for _ in range(6)] + [[41, 42]]
        save_preferences(self.data, self.rows, 500)
        self.d = Desktop.__new__(Desktop)
        self.d.root = self.root
        self.d.data = self.data
        self.d.active = ""
        self.d.closing = self.d.installing = False
        self.d.control = SimpleNamespace(busy=False, manager=SimpleNamespace(), snapshot=Mock())
        self.d.discord = "private"
        self.d.status = tk.StringVar(self.root)
        self.d.display_snapshot = Mock()
        for flag in FLAGS:
            setattr(self.d, flag, tk.BooleanVar(self.root, True))
        self.d.target = tk.StringVar(self.root, "4100")
        self.d.minimum = tk.StringVar(self.root, "3200")
        self.d.limit = tk.StringVar(self.root, "25")
        self.d.coach = CoachPage(self.root, self.data, Mock())
        self.p = Profiles(self.root, self.d)

    def test_switch_and_restore(self):
        p, d = self.p, self.d
        p.new_name.set("두 번째")
        p.create_button.invoke()
        self.assertEqual(p.name.get(), "두 번째")
        d.target.set("4500")
        d.club.set(False)
        d.coach.boxes[-1][0].set(EMPTY)
        d.coach.boxes[0][0].set(TRAITS[41])
        d.coach.budget.set("1200")
        d.coach.submit(False)
        self.assertEqual(_load(p.path)[1]["두 번째"]["cp"], 1200)
        d.control.manager.rank_read_at = d.control.manager.current_rank = d.control.manager.starting_rank = 4200
        p.selector.set("기본")
        p.selector.event_generate("<<ComboboxSelected>>")
        self.assertEqual(d.coach.preferences(), (self.rows, 500))
        self.assertEqual(d.target.get(), "4100")
        self.assertTrue(d.club.get())
        self.assertEqual(set(vars(d.control.manager).values()), {None})
        p.switch("두 번째")
        d.target.set("1")
        d.coach.budget.set("300")
        restored = Profiles(self.root, d)
        self.assertEqual(restored.name.get(), "두 번째")
        self.assertEqual(d.target.get(), "4500")
        self.assertFalse(d.club.get())
        self.assertEqual(d.coach.preferences(), ([[41]] + [[]] * 5 + [[42]], 1200))
        self.assertNotIn("private", p.path.read_text(encoding="utf-8"))

    def test_guard_and_delete(self):
        p = self.p
        p.new_name.set("B")
        p.create()
        p.new_name.set(" b ")
        with self.assertRaises(ValueError):
            p.create()
        self.d.active = "manager"
        p.refresh_state()
        self.assertTrue(p.selector.instate(["disabled"]))
        with self.assertRaises(ValueError):
            p.switch("기본")
        self.d.active = ""
        with patch("fc_manager.profiles.messagebox.askyesno", return_value=True):
            p.delete()
        self.assertEqual(_load(p.path)[0], "기본")
        self.assertTrue(p.delete_button.instate(["disabled"]))
        with self.assertRaises(ValueError):
            p.delete()

    def test_failed_switch_keeps_previous_settings_and_rank(self):
        p = self.p
        p.new_name.set("B")
        p.create()
        self.d.control.manager.current_rank = 4200
        self.d.limit.set("30")
        previous = p.path.read_bytes()
        with patch("fc_manager.profiles._replace_file", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                p.switch("기본")
        self.assertEqual(self.d.control.manager.current_rank, 4200)
        self.assertEqual(self.d.limit.get(), "30")
        self.assertEqual(p.name.get(), "B")
        self.assertEqual(p.path.read_bytes(), previous)

    def test_corrupt_file_is_preserved_on_recovery(self):
        self.p.path.write_bytes(b"broken")
        p = Profiles(self.root, self.d)
        p.save()
        self.assertEqual(p.path.with_suffix(".json.bak").read_bytes(), b"broken")
        self.assertEqual(_load(p.path)[0], "기본")

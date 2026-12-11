import tempfile
import unittest
from pathlib import Path
from PIL import Image
from fc_manager.manager_stats import MatchStats
from fc_manager.analysis import recent
from fc_manager.reconcile import proposals


class ReconcileTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.stats = MatchStats(self.root, lambda text: None)
        self.stats.register(None, Image.new("RGB", (1280, 720)))
        local = recent(self.root)[0]
        self.path = local["path"]
        self.match = dict(ouid="me", match_id="id1", time=local["time"], score=(3, 2), outcome="win")

    def test_only_approved_records_are_restored_once(self):
        approved = proposals(self.stats, [self.match])
        self.assertEqual(list(approved), [self.path.name])
        self.stats._repair_unclassified(approved)
        again = MatchStats(self.root, lambda text: None)
        self.assertEqual(again.total["Count"], 1)
        self.assertEqual(again.total["Win"], 1)
        self.assertEqual(recent(self.root)[0]["score"], (3, 2))
        self.assertFalse(proposals(again, [self.match]))
        self.assertTrue(list((again.diagnostics / "repairs").glob("*.csv")))

    def test_ambiguous_or_unrelated_matches_are_excluded(self):
        self.assertFalse(proposals(self.stats, [self.match, dict(self.match, match_id="id2")]))
        self.assertFalse(proposals(self.stats, [dict(self.match, time="2001-01-01 00:01:01")]))
        self.stats.register((2, 1), Image.new("RGB", (1280, 720)))
        self.assertFalse(proposals(self.stats, [self.match]))

    def test_modified_capture_cannot_receive_old_approval(self):
        approved = proposals(self.stats, [self.match])
        Image.new("RGB", (1280, 720), "red").save(self.path)
        self.stats._repair_unclassified(approved)
        self.assertEqual(self.stats.total["Unclassified"], 1)

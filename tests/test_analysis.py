import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from PIL import Image

from fc_manager.analysis import insights, recent, summary, time_bands
from fc_manager.manager_stats import MatchStats, SAMPLE_FIELDS


class AnalysisTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.diagnostics = self.root / "오류확인용_보내기"
        self.results = self.diagnostics / "result_samples/samples.csv"
        self.points = self.diagnostics / "point_samples/point_samples.csv"

    def write(self, path, *rows):
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8-sig", newline="") as file:
            csv.writer(file).writerows(rows)

    def test_native_samples_with_missing_scores_and_unknowns(self):
        stats = MatchStats(self.root, self.fail)
        frame = Image.new("RGB", (80, 60))
        stats.register(None, frame)
        stats.register(None, frame, outcome="draw")
        stats.register((3, 1), frame)
        stats.register((1, 0), frame)
        rows = recent(self.root)
        self.assertEqual([row["outcome"] for row in rows], ["win", "win", "draw", "unclassified"])
        self.assertEqual([row["score"] for row in rows], [(1, 0), (3, 1), None, None])
        self.assertTrue(all(row["path"].is_file() for row in rows))
        self.assertEqual(recent(self.root, 2), rows[:2])
        self.assertEqual(recent(self.root, 0), [])
        self.assertEqual(
            summary(rows),
            dict(count=4, known=3, scored=2, gf=2, ga=0.5, wins=2, draws=1, losses=0, rate=2 / 3, streak=2),
        )
        self.assertIsNone(summary(rows[-1:])["rate"])
        self.assertEqual(summary(rows[-1:])["streak"], 0)

    def test_receipts_and_rewritten_outcomes_preserve_original_png(self):
        name = "Result_20250101_000000_match0001_unclassified.png"
        row = ["2025-01-01 00:00:00", 1, 1, 1, "unclassified", name]
        self.write(self.results, SAMPLE_FIELDS, row)
        image = self.results.parent / name
        Image.new("RGB", (8, 8)).save(image)
        self.write(self.points, (*SAMPLE_FIELDS[:5], "match_score"), (*row[:5], "점수 인식 실패"))
        fixes = {name: dict(day="2025-01-01", outcome="loss", sha256="a" * 64)}
        path = self.root / "stats.json"
        path.write_text(json.dumps({"ResultCorrections": fixes}))
        expected = [dict(time=row[0], outcome="loss", score=None, path=image)]
        self.assertEqual(recent(self.root), expected)
        path.unlink()
        row[4] = "loss"
        self.write(self.results, SAMPLE_FIELDS, row)
        self.assertEqual(recent(self.root), expected)

    def test_corrected_scores_validate_evidence_before_and_after_csv_repair(self):
        name = "Result_20250101_000000_match0001_unclassified.png"
        row = ["2025-01-01 00:00:00", 1, 1, 1, "unclassified", name]
        fix = dict(day="2025-01-01", outcome="win", sha256="a" * 64, score=[2, 0])
        path = self.root / "stats.json"
        path.write_text(json.dumps({"ResultCorrections": {name: fix}}))
        for outcome in ("unclassified", "win"):
            row[4] = outcome
            self.write(self.results, SAMPLE_FIELDS, row)
            self.assertEqual(recent(self.root)[0]["score"], (2, 0))
        for invalid in (
            dict(score=[0, 2]),
            dict(score=[True, 0]),
            dict(score=[2, -1]),
            dict(score="2:0"),
            dict(day="2025-01-02"),
            dict(sha256="invalid"),
            dict(outcome="loss", score=[0, 2]),
        ):
            path.write_text(json.dumps({"ResultCorrections": {name: {**fix, **invalid}}}))
            self.assertIsNone(recent(self.root)[0]["score"])

    def test_invalid_rows_missing_images_and_mismatched_scores(self):
        self.assertEqual(recent(self.root), [])
        stamp = "2025-01-01 12:00:00"
        row = [stamp, 1, 1, 10, "draw", "../outside.png"]
        self.write(
            self.results,
            SAMPLE_FIELDS,
            row,
            row,
            ["2025-02-30 12:00:00", 1, 1, 11, "win", "bad.png"],
            ["2025-01-01 11:59:59", 1, 1, 9, "win", "missing.png"],
            ["2025-01-02 12:00:00", 1],
        )
        self.write(
            self.points,
            (*SAMPLE_FIELDS[:5], "match_score"),
            [stamp, 1, 1, 10, "draw", "1:0"],
            [stamp, 1, 1, 9, "win", "1:0"],
        )
        rows = recent(self.root)
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(row["path"] is None and row["score"] is None for row in rows))
        self.assertEqual([band["known"] for band in time_bands(rows)], [0, 1, 1, 0])

    def test_redirected_png_and_csv(self):
        name = "Result_20250101_000000_match0001_draw.png"
        self.write(self.results, SAMPLE_FIELDS, ["2025-01-01 00:00:00", 1, 1, 1, "draw", name])
        outside = self.root / "outside.png"
        Image.new("RGB", (8, 8)).save(outside)
        try:
            (self.results.parent / name).symlink_to(outside)
        except OSError:
            self.skipTest("File symlinks unavailable")
        self.assertIsNone(recent(self.root)[0]["path"])
        moved = self.results.rename(self.root / "other.csv")
        self.results.symlink_to(moved)
        self.assertEqual(recent(self.root), [])

    def test_trends_use_disjoint_windows_and_require_evidence(self):
        wins = [dict(outcome="win", score=(3, 2))] * 10
        losses = [dict(outcome="loss", score=(0, 1))] * 10
        unknown = [dict(outcome="unclassified", score=None)] * 10
        trend, tip = insights(wins + losses)
        self.assertIn("+100.0%p", trend)
        self.assertIn("수비", tip)
        self.assertIn("무득점", insights(losses + wins)[1])
        self.assertNotIn("%p", insights(unknown + wins)[0])
        self.assertIsNone(summary([])["gf"])


if __name__ == "__main__":
    unittest.main()

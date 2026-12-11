from pathlib import Path
from queue import Queue
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from fc_manager import nexon
from fc_manager.nexon_ui import NexonPage


def fixture():
    return {
        "matchId": "m1",
        "matchType": 52,
        "matchDate": "2026-12-11T16:25:04Z",
        "matchInfo": [
            {
                "ouid": "other",
                "matchDetail": {"matchEndType": 0, "matchResult": "패"},
                "shoot": {"goalTotalDisplay": 1, "shootTotal": 7},
            },
            {
                "ouid": "own",
                "matchDetail": {"matchEndType": 0, "matchResult": "승", "possession": 40},
                "shoot": {"goalTotalDisplay": 3, "shootTotal": 5},
                "pass": {"passTry": 50, "passSuccess": 35},
                "player": [
                    {"spId": 123456789, "status": {"spRating": 8.5, "goal": 2, "assist": 1}},
                    {"spId": 87654, "spPosition": 28, "status": {"spRating": 0, "goal": 0}},
                ],
            },
        ],
    }


class NexonTests(unittest.TestCase):
    def test_request_paths_deduplication_and_player_perspective(self):
        with patch.object(nexon, "_get", side_effect=[{"ouid": "own"}, ["m1", "m1"], fixture()]) as get:
            rows, skipped = nexon.recent_matches("내 팀", "secret")
        self.assertEqual(skipped, 1)
        self.assertEqual(get.call_args_list[0].args, ("/fconline/v1/id?nickname=%EB%82%B4+%ED%8C%80", "secret"))
        self.assertEqual(
            get.call_args_list[1].args[0], "/fconline/v1/user/match?ouid=own&matchtype=52&offset=0&limit=10"
        )
        self.assertEqual(get.call_args_list[2].args[0], "/fconline/v1/match-detail?matchid=m1")
        (row,) = rows
        self.assertEqual(row["time"], "2026-12-12 01:25:04")
        self.assertEqual(row["score"], (3, 1))
        self.assertEqual(row["outcome"], "win")
        self.assertEqual(row["pass_rate"], 70)
        self.assertEqual(row["players"], [dict(spid=123456789, rating=8.5, goals=2, assists=1)])
        self.assertIn("패스", nexon.advice(rows))
        self.assertIn("슛", nexon.advice(rows))

    def test_invalid_details_cannot_repair_results(self):
        for field, value in [
            ("matchId", "wrong"),
            ("matchType", 50),
            ("matchDate", "bad"),
            ("matchInfo", []),
            ("matchInfo", [None, None]),
        ]:
            self.assertIsNone(nexon.parse_match(dict(fixture(), **{field: value}), "m1", "own"))
        self.assertIsNone(nexon.parse_match(fixture(), "m1", "wrong"))
        for key, value in [("matchEndType", 1), ("matchEndType", None), ("matchResult", "패")]:
            data = fixture()
            data["matchInfo"][1]["matchDetail"][key] = value
            self.assertIsNone(nexon.parse_match(data, "m1", "own"))
        data = fixture()
        data["matchInfo"][1]["shoot"]["goalTotalDisplay"] = 0
        self.assertIsNone(nexon.parse_match(data, "m1", "own"))

    def test_draw_missing_stats_and_local_dates(self):
        data = fixture()
        data["matchDate"] = "2026-09-10T17:30:00"
        for side in data["matchInfo"]:
            side.update(
                shoot={"goalTotal": 0},
                matchDetail={"matchResult": "무", "matchEndType": 0},
                **{"pass": {"passTry": 0, "passSuccess": 0}},
            )
        row = nexon.parse_match(data, "m1", "own")
        self.assertEqual(row["time"], "2026-09-10 17:30:00")
        self.assertEqual(row["outcome"], "draw")
        self.assertIsNone(row["pass_rate"])
        self.assertIsNone(row["shots"])
        self.assertIsNone(row["possession"])
        stats = nexon.summary([row, nexon.parse_match(fixture(), "m1", "other")])
        self.assertEqual((stats["loss"], stats["draw"], stats["shots"]), (1, 1, 7))

    def test_no_redirect_or_error_body_disclosure(self):
        with patch.object(nexon, "HTTPSConnection") as connect:
            conn = connect.return_value
            for status in (301, 401, 429, 500):
                conn.getresponse.return_value.status = status
                with self.assertRaises(nexon.NexonError) as error:
                    nexon._get("/id", "sensitive")
                self.assertNotIn("sensitive", str(error.exception))
            self.assertEqual(conn.request.call_count, 4)
            conn.request.assert_called_with("GET", "/id", headers={"x-nxopen-api-key": "sensitive"})
            self.assertEqual(conn.close.call_count, 4)

    def test_settings_use_dpapi_and_tolerate_corruption(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "nexon.json"
            self.assertEqual(nexon.load_settings(path), ("", ""))
            with patch.object(nexon, "protect", return_value="encrypted") as lock:
                nexon.save_settings(path, "내팀", "sensitive")
                lock.assert_called_once_with("sensitive")
            self.assertNotIn("sensitive", path.read_text("utf-8"))
            with patch.object(nexon, "unprotect", return_value="sensitive") as unlock:
                self.assertEqual(nexon.load_settings(path), ("내팀", "sensitive"))
                unlock.assert_called_once_with("encrypted")
            path.write_text("bad")
            with self.assertRaises(nexon.NexonError):
                nexon.load_settings(path)

    def test_repair_is_opt_in_and_excludes_key_and_players(self):
        page = NexonPage.__new__(NexonPage)
        page.names, page.results, page.controls = {}, Queue(), []
        page.path, page.status, page.display = Mock(), Mock(), Mock()
        page.desktop = SimpleNamespace(events=Queue())
        row = nexon.parse_match(fixture(), "m1", "own")
        with (
            patch.object(nexon, "recent_matches", return_value=([row], 0)),
            patch.object(nexon, "save_settings"),
            patch.object(nexon, "player_names", side_effect=nexon.NexonError),
        ):
            page.fetch("내팀", "private", False)
            page.poll()
            self.assertTrue(page.desktop.events.empty())
            page.fetch("내팀", "private", True)
            page.poll()
            self.assertEqual(
                page.desktop.events.get_nowait(),
                (
                    "nexon_matches",
                    [
                        dict(
                            nickname="내팀",
                            ouid="own",
                            match_id="m1",
                            outcome="win",
                            score=(3, 1),
                            time="2026-12-12 01:25:04",
                        )
                    ],
                ),
            )

    def test_tk_manual_lookup_and_clear(self):
        import tkinter as tk
        from fc_manager.dashboard import theme

        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.addCleanup(root.destroy)
        theme(root)
        root.geometry("790x460")
        desktop = SimpleNamespace(data=self.enterContext(TemporaryDirectory()), events=Queue())
        page = NexonPage(root, desktop)
        self.assertFalse(page.repair.get())
        page.nickname.set("내팀")
        page.key.set("private")
        page.repair.set(True)
        row = nexon.parse_match(fixture(), "m1", "own")
        finished = tk.BooleanVar(root, False)

        def check():
            if page.busy:
                root.after(20, check)
            else:
                finished.set(True)

        with (
            patch.object(nexon, "recent_matches", return_value=([row], 0)),
            patch.object(nexon, "protect", return_value="encrypted"),
            patch.object(nexon, "player_names", return_value={123456789: "선수명"}),
        ):
            page.refresh()
            root.after(20, check)
            timeout = root.after(2000, lambda: finished.set(False))
            root.wait_variable(finished)
            root.after_cancel(timeout)
            root.update()
        self.assertTrue(finished.get())
        self.assertFalse(page.repair.get())
        self.assertEqual(page.matches.selection(), ("0",))
        (player,) = page.players.get_children()
        self.assertIn("선수명", page.players.item(player, "values")[0])
        self.assertEqual(desktop.events.get_nowait()[0], "nexon_matches")
        self.assertTrue(page.path.exists())
        page.clear()
        self.assertFalse(page.path.exists())
        self.assertEqual(page.matches.get_children(), ())
        self.assertEqual(page.key.get(), "")

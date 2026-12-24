import csv
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import cv2
import numpy as np
from PIL import Image

from fc_manager import manager_patterns as p
from fc_manager.manager import Manager
from fc_manager.manager_stats import MatchStats, day_key, record
from fc_manager.manager_vision import (
    Detector,
    bits,
    esc_caption,
    is_network_error,
    label_matches,
    read_points,
    read_score,
    reference_frame,
)
from fc_manager.runtime import assets_directory
from fc_manager.windows import WindowUnavailable


def ink(array, x, y, mask):
    region = array[y : y + mask.shape[0], x : x + mask.shape[1]]
    region[mask] = 255


def scoreboard(left=2, right=1):
    arr = np.zeros((759, 1296, 3), dtype=np.uint8)
    for n, x in ((left, 580), (right, 680)):
        glyph = bits(p.DIGITS[n], 1568, "big").reshape(56, 28)
        glyph = cv2.resize(glyph.astype(np.uint8), (42, 84), interpolation=cv2.INTER_NEAREST)
        ink(arr, x, 105, glyph.astype(bool))
    for x, y in ((480, 240), (640, 240), (180, 320), (380, 350), (499, 240), (530, 240), (600, 240)):
        arr[y, x] = 255
    return arr


def put_label(arr, pattern):
    x, y, w, h, encoded = pattern
    ink(arr, x, y, bits(encoded, w * h).reshape(h, w))


def point_frame(n):
    arr = scoreboard()
    put_label(arr, p.RANK)
    for i, char in enumerate(str(abs(n))):
        encoded = p.POINT_DIGITS[int(char)].split(":")[1].split(",")[0]
        glyph = bits(encoded, 240).reshape(20, 12)
        ink(arr, 995 + 13 * i, 324, glyph)
    if n < 0:
        arr[333:335, 986:992] = 255
    return arr


def client(ref):
    return Image.fromarray(ref[31:751, 8:1288])


class Context:
    def __init__(self, root, assets, image):
        self.data, self.assets, self.image = root, assets, image
        self.keys, self.notifications, self.messages = [], [], []
        self.interrupted = False

    def capture(self):
        if self.interrupted:
            raise WindowUnavailable("foreground")
        return self.image

    def log(self, message):
        pass

    def notify(self, title, message):
        self.notifications.append(title)
        self.messages.append(message)

    def key(self, key):
        self.keys.append(key)

    def click(self, x, y):
        self.keys.append((x, y))

    def stop_requested(self):
        return False


class ManagerVisionTests(unittest.TestCase):
    def test_scores_all_glyphs_and_signed_points(self):
        for digit in range(10):
            with self.subTest(digit=digit):
                self.assertEqual(read_score(scoreboard(digit, (digit + 1) % 10)), (digit, (digit + 1) % 10))
                self.assertEqual(read_points(point_frame(digit)), digit)
        self.assertEqual(read_points(point_frame(-12)), -12)
        arr = point_frame(9)
        arr[333, 986:990] = 255
        self.assertIsNone(read_points(arr))
        league = scoreboard()
        put_label(league, p.LEAGUE)
        self.assertEqual(read_points(league), "league")
        self.assertIsNone(read_points(scoreboard()))
        self.assertIsNone(read_score(np.zeros((759, 1296, 3), np.uint8)))

    def test_context_fingerprints_and_skip_caption(self):
        frame = np.zeros((759, 1296, 3), np.uint8)
        frame[200:470, 360:900] = 255
        self.assertFalse(is_network_error(frame))
        body = bits(p.NETWORK_BODIES[0], 216 * 16).reshape(16, 216)
        frame[367:383, 495:711][body] = 0
        self.assertTrue(is_network_error(frame))
        self.assertFalse(label_matches(frame, p.LEVELUP))
        self.assertFalse(esc_caption(frame, 0, 0, 27, 26))
        frame[4:11, 32:52] = 255
        self.assertTrue(esc_caption(frame, 0, 0, 27, 26))

    def test_templates_are_loaded_from_release_and_positions_map_to_client(self):
        with assets_directory() as assets:
            detector = Detector(assets)
            for w, h, folder in ((1280, 720, "templates"), (2560, 1440, "templates_2560")):
                f = Image.new("RGB", (w, h))
                with Image.open(assets / folder / "space_2.png") as template:
                    x, y = w * 3 // 8 + 1, h * 3 // 5 + 1
                    f.paste(template, (x, y))
                    tw, th = template.size
                match = detector.detect(f, reference_frame(f), 10, {})
                self.assertIsNotNone(match)
                self.assertEqual(match.button.file, "space_2")
                self.assertAlmostEqual(match.x, (x + tw / 2) * 960 / w, places=2)
                self.assertAlmostEqual(match.y, (y + th / 2) * 540 / h, places=2)
            f = client(scoreboard())
            with Image.open(assets / "templates" / "click_2.png") as verify:
                f.paste(verify, (600, 440))
            self.assertIsNone(detector.detect(f, reference_frame(f), 1, {}))


class ManagerRunTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        assets = self.enterContext(assets_directory())
        self.ctx = Context(Path(self.tmp.name), assets, client(point_frame(12)))
        with Image.open(assets / "templates" / "reward_next.png") as next_image:
            self.ctx.image.paste(next_image, (975, 665))
        self.now = 0
        self.manager = Manager(self.ctx, clock=lambda: self.now)

    def tick(self, delta):
        self.now += delta
        self.manager.tick()

    def test_progress_alert_counts_today_and_merges_with_limit(self):
        m = self.manager
        for completed, limit, expected in (
                (18, 0, []), (19, 0, ["FC 감독모드 오늘 20판 진행 알림"]),
                (39, 0, ["FC 감독모드 오늘 40판 진행 알림"]),
                (19, 20, ["FC 감독모드 설정 20판 완료"]),
                (4, 5, ["FC 감독모드 설정 5판 완료"])):
            with self.subTest(completed=completed, limit=limit):
                m.stop()
                m.start(limit=limit)
                m.result_counted = False
                m.run_stats.update(Count=completed, Draw=completed)
                m.stats.session["Count"] = completed + 1
                m.stats.daily[day_key()] = record({"Count": completed, "Draw": completed})
                self.ctx.notifications.clear()
                self.tick(0.6)
                self.tick(3.6)
                self.tick(0.5)
                self.assertEqual(self.ctx.notifications, expected)

    def test_korean_midnight_resets_daily_notifications_but_not_run_or_total(self):
        m = self.manager
        with patch("fc_manager.manager_stats.day_key", return_value="2026-12-24") as day:
            m.start(limit=45)
            m.run_stats = record({"Count": 24, "Win": 24})
            m.stats.daily[day.return_value] = record({"Count": 24, "Win": 24})
            m.stats.total = record({"Count": 124, "Win": 124})
            day.return_value = "2026-12-25"
            self.tick(.1)
            self.tick(.1)
            self.assertEqual(self.ctx.notifications, ["FC 감독모드 오늘 0판 · 일일 집계 시작"])
            self.assertEqual(m.run_count, 24)
            self.assertEqual(m.stats.total["Count"], 124)
            self.assertEqual(m.stats.today["Count"], 0)
            self.assertEqual(m.limit, 45)
            for _ in range(20):
                m._record_match((1, 0), self.ctx.image)
            self.assertEqual(self.ctx.notifications, ["FC 감독모드 오늘 0판 · 일일 집계 시작", "FC 감독모드 오늘 20판 진행 알림"])
            self.assertEqual(m.run_count, 44)
            self.assertEqual(m.stats.today["Count"], 20)
            self.assertEqual(m.stats.daily["2026-12-24"]["Count"], 24)
            m._record_match((1, 0), self.ctx.image)
            self.assertTrue(m.finish_after)
            m._finish_match()
            self.assertIn("오늘 21판", self.ctx.messages[-1])
            self.assertIn("이번 실행 45판", self.ctx.messages[-1])
            self.assertEqual(m.stats.total["Count"], 145)

    def test_summary_distinguishes_current_run_from_program_total(self):
        self.manager.start()
        self.manager.run_stats.update(Count=20, Win=20)
        self.manager.stats.session["Count"] = 25
        summary = self.manager.summary()
        self.assertIn("시작 후 20판", summary)
        self.assertIn("도우미 실행 후 25판", summary)

    def test_end_report_uses_classified_run_results_and_coach_totals_once(self):
        m = self.manager
        m.reports.coach(True, 350, "고용 성공")
        m.reports.coach(False, 50, "사용자 중지")
        m.start()
        for score in ((2, 1), (1, 1), (0, 1), None):
            m._record_match(score, self.ctx.image)
        m.resume_after_maintenance()
        m.stop()
        m.stop()
        self.assertEqual(self.ctx.notifications.count("FC 감독모드 종료 리포트"), 1)
        for detail in ("4판", "1승 1무 1패", "승률 33.3%", "미분류 1판", "코치 영입 1명 · 소모 400 CP", "사용자 중지"):
            self.assertIn(detail, self.ctx.messages[-1])
        m.start()
        m._record_match(None, self.ctx.image)
        m.stop("FC 온라인 종료")
        for detail in ("이번 실행 1판", "승률 —", "미분류 1판", "코치 영입 0명 · 소모 0 CP", "FC 온라인 종료"):
            self.assertIn(detail, self.ctx.messages[-1])
        self.assertEqual(m.stats.session["Count"], 5)

    def test_real_reward_settles_scores_counts_once_and_stops_after_space(self):
        m = self.manager
        m.confirm_rank(3000)
        m.start(parking=True, target=3010)
        self.tick(0.6)
        self.assertIsNotNone(m.pending)
        self.tick(3.49)
        self.assertFalse(self.ctx.keys)
        self.tick(0.02)
        self.assertTrue(m.running)
        self.tick(0.31)
        self.assertEqual(self.ctx.keys, ["space"])
        self.assertFalse(m.running)
        self.assertEqual((m.stats.total["Win"], m.run_count, m.current_rank), (1, 1, 3012))
        self.assertEqual(self.ctx.notifications, ["FC 감독모드 종료 리포트"])
        self.assertIn("주차 목표점수 도달", self.ctx.messages[0])
        self.assertEqual(len(list((m.stats.diagnostics / "point_samples" / "full").glob("*.png"))), 1)
        self.assertEqual(MatchStats(self.ctx.data, self.ctx.log).total["Win"], 1)
        with self.assertRaises(ValueError):
            m.start(parking=True, target=3010)
        m.start(limit=1)
        self.tick(0.6)
        self.assertEqual(m.run_count, 0)
        self.assertEqual(self.ctx.keys, ["space", "space"])

    def test_result_with_dim_landmarks_and_readable_score_is_counted(self):
        for x, y in ((480, 240), (640, 240)):
            self.ctx.image.putpixel((x - 8, y - 31), (80, 80, 80))
        self.manager.start()
        self.tick(0.6)
        self.assertIsNotNone(self.manager.pending)
        self.tick(3.6)
        self.assertEqual(self.manager.run_count, 1)
        self.assertEqual(self.manager.stats.session["Win"], 1)
        self.assertEqual(self.ctx.keys, ["space"])
        self.tick(2)
        self.assertEqual(self.manager.run_count, 1)

    def test_twenty_matches_count_once_and_send_limit_notification(self):
        from fc_manager.manager_vision import BUTTONS, Recognition
        lobby = next(b for b in BUTTONS if b.file == "click_1")
        for x, y in ((480, 240), (640, 240)):
            self.ctx.image.putpixel((x - 8, y - 31), (80, 80, 80))
        self.manager.start(limit=20)
        for number in range(1, 21):
            if number > 1:
                self.manager._act(Recognition(lobby, 10, 20), self.ctx.image)
            self.tick(2)
            self.tick(3.6)
            self.assertEqual(self.manager.run_count, number)
            if number < 20:
                self.tick(2)
                self.assertEqual(self.manager.run_count, number)
        self.assertEqual(self.manager.stats.session["Count"], 20)
        self.assertEqual(self.ctx.notifications, ["FC 감독모드 설정 20판 완료"])
        self.assertFalse(self.manager.running)

    def test_match_progress_then_next_counts_without_old_reward_landmarks(self):
        from fc_manager.manager_vision import BUTTONS, Recognition
        for x, y in ((480, 240), (640, 240), (180, 320), (380, 350)):
            self.ctx.image.putpixel((x - 8, y - 31), (30, 30, 30))
        m = self.manager
        m.start()
        skip = next(b for b in BUTTONS if b.file == "skip")
        m._act(Recognition(skip, 10, 20), self.ctx.image)
        self.ctx.keys.clear()
        self.tick(1)
        self.assertIsNotNone(m.pending)
        self.tick(3.6)
        self.assertEqual((m.run_count, m.stats.session["Win"]), (1, 1))
        self.assertEqual(self.ctx.keys, ["space"])
        self.tick(2)
        self.assertEqual(m.run_count, 1)
        self.assertEqual(self.ctx.keys, ["space", "space"])

    def test_match_progress_then_unreadable_result_counts_as_unclassified(self):
        from fc_manager.manager_vision import BUTTONS, Recognition
        arr = np.asarray(self.ctx.image).copy()
        arr[70:400, :950] = 0
        self.ctx.image = Image.fromarray(arr)
        self.manager.start()
        skip = next(b for b in BUTTONS if b.file == "skip")
        self.manager._act(Recognition(skip, 10, 20), self.ctx.image)
        self.tick(1)
        self.tick(3.6)
        for _ in range(12):
            self.tick(0.3)
        self.assertEqual((self.manager.run_count, self.manager.stats.session["Unclassified"]), (1, 1))

    def test_connection_error_clears_unfinished_match_before_next(self):
        from fc_manager.manager_vision import BUTTONS, NETWORK, Recognition
        arr = np.asarray(self.ctx.image).copy()
        arr[70:400, :950] = 0
        self.ctx.image = Image.fromarray(arr)
        self.manager.start()
        skip = next(b for b in BUTTONS if b.file == "skip")
        self.manager._act(Recognition(skip, 10, 20), self.ctx.image)
        self.manager._act(Recognition(NETWORK, 10, 20), self.ctx.image)
        self.tick(1)
        self.tick(4)
        self.assertEqual(self.manager.run_count, 0)

    def test_lobby_return_counts_missed_result_before_reward_callback(self):
        from fc_manager.manager_vision import BUTTONS, Recognition
        m = self.manager
        m.start()
        observed = []
        m.on_lobby = lambda: observed.append(m.run_count) or True
        skip = next(b for b in BUTTONS if b.file == "s")
        confirm = next(b for b in BUTTONS if b.file == "click_3")
        lobby = next(b for b in BUTTONS if b.file == "click_1")
        m._act(Recognition(skip, 10, 20), self.ctx.image)
        m._act(Recognition(confirm, 10, 20), self.ctx.image)
        m._act(Recognition(lobby, 10, 20), self.ctx.image)
        m._act(Recognition(lobby, 10, 20), self.ctx.image)
        self.assertEqual((m.run_count, m.stats.session["Unclassified"]), (1, 1))
        self.assertEqual(observed, [1, 1])

    def test_lobby_fallback_stops_at_limit_before_next_match_or_rewards(self):
        from fc_manager.manager_vision import BUTTONS, Recognition
        m = self.manager
        m.start(limit=1)
        m.on_lobby = Mock()
        skip = next(b for b in BUTTONS if b.file == "s")
        lobby = next(b for b in BUTTONS if b.file == "click_1")
        m._act(Recognition(skip, 10, 20), self.ctx.image)
        m._act(Recognition(lobby, 100, 200), self.ctx.image)
        self.assertFalse(m.running)
        self.assertEqual(m.run_count, 1)
        self.assertNotIn((100, 200), self.ctx.keys)
        m.on_lobby.assert_not_called()

    def test_ready_then_return_without_playing_does_not_count(self):
        from fc_manager.manager_vision import BUTTONS, Recognition
        m = self.manager
        m.start()
        ready = next(b for b in BUTTONS if b.file == "click_4")
        lobby = next(b for b in BUTTONS if b.file == "click_1")
        m._act(Recognition(ready, 10, 20), self.ctx.image)
        m._act(Recognition(lobby, 10, 20), self.ctx.image)
        self.assertEqual(m.run_count, 0)

    def test_tier_result_counts_only_pending_match_and_respects_limit(self):
        from fc_manager.manager_vision import BUTTONS, Recognition
        tier = next(b for b in BUTTONS if b.file == "tier_result")
        skip = next(b for b in BUTTONS if b.file == "skip")
        m = self.manager
        m.start(limit=1)
        m._act(Recognition(tier, 10, 20, "강등"), self.ctx.image)
        self.assertEqual(m.run_count, 0)
        m._act(Recognition(skip, 10, 20), self.ctx.image)
        m._act(Recognition(tier, 10, 20, "강등"), self.ctx.image)
        self.assertEqual((m.run_count, m.stats.session["Unclassified"]), (1, 1))
        self.assertFalse(m.running)
        self.assertEqual(self.ctx.notifications, ["감독모드 강등", "FC 감독모드 설정 1판 완료"])
        self.assertIn("강등 2회", self.ctx.messages[-1])

    def test_reward_then_levelup_and_tier_do_not_count_same_match_twice(self):
        from fc_manager.manager_vision import BUTTONS, LEVEL_UP, Recognition
        m = self.manager
        m.start()
        self.tick(0.6)
        self.tick(3.6)
        self.assertEqual(m.run_count, 1)
        m._act(Recognition(LEVEL_UP, 10, 20), self.ctx.image)
        tier = next(b for b in BUTTONS if b.file == "tier_result")
        m._act(Recognition(tier, 10, 20, "강등"), self.ctx.image)
        self.tick(2)
        self.tick(4)
        self.assertEqual(m.run_count, 1)

    def test_tier_popup_before_reward_and_result_after_reward_notify_once(self):
        from fc_manager.manager_vision import BUTTONS, Recognition
        popup = next(b for b in BUTTONS if b.file == "tier_popup")
        tier = next(b for b in BUTTONS if b.file == "tier_result")
        m = self.manager
        m.start()
        m._act(Recognition(popup, 10, 20, "강등"), self.ctx.image)
        self.tick(2)
        self.tick(3.6)
        m._act(Recognition(tier, 10, 20, "강등"), self.ctx.image)
        self.assertEqual(m.run_count, 1)
        self.assertEqual(self.ctx.notifications, ["감독모드 강등"])

    def test_dim_landmarks_without_score_do_not_count(self):
        arr = np.asarray(self.ctx.image).copy()
        arr[70:175, 500:760] = 0
        for x, y in ((480, 240), (640, 240)):
            arr[y - 31, x - 8] = 80
        self.ctx.image = Image.fromarray(arr)
        self.manager.start()
        self.tick(0.6)
        self.tick(4)
        self.assertEqual(self.manager.run_count, 0)
        self.assertFalse(self.ctx.keys)

    def test_result_temporarily_obscured_is_rechecked_before_counting(self):
        self.manager.start()
        self.tick(0.6)
        valid = self.ctx.image.copy()
        hidden = np.asarray(valid).copy()
        hidden[650:715, 950:1120] = 0
        self.ctx.image = Image.fromarray(hidden)
        self.tick(3.6)
        self.assertEqual(self.manager.run_count, 0)
        self.assertFalse(self.ctx.keys)
        self.ctx.image = valid
        self.tick(0.35)
        self.assertEqual(self.manager.run_count, 1)
        self.assertEqual(self.ctx.keys, ["space"])

    def test_unreadable_score_is_counted_as_unclassified(self):
        arr = np.asarray(self.ctx.image).copy()
        arr[70:175, 500:760] = 0
        self.ctx.image = Image.fromarray(arr)
        self.manager.start()
        self.tick(0.6)
        self.tick(3.6)
        for _ in range(12):
            self.tick(0.3)
        self.assertEqual(self.manager.run_count, 1)
        self.assertEqual(self.manager.stats.session["Unclassified"], 1)

    def test_unrecognized_result_sends_one_diagnostic_when_screen_persists(self):
        arr = np.asarray(self.ctx.image).copy()
        arr[70:175, 500:760] = 0
        for x, y in ((480, 240), (640, 240)):
            arr[y - 31, x - 8] = 80
        self.ctx.image = Image.fromarray(arr)
        self.ctx.report = Mock()
        self.manager.start()
        for _ in range(10):
            self.tick(0.7)
        self.assertEqual(self.manager.run_count, 0)
        self.assertEqual(self.ctx.keys, [])
        self.ctx.report.assert_called_once()
        self.assertIn("경기 결과", self.ctx.report.call_args.args[0])

    def test_tier_result_retries_ocr_before_advancing(self):
        frame = np.zeros((759, 1296, 3), dtype=np.uint8)
        put_label(frame, p.TIERRESULT)
        self.ctx.image = client(frame)
        with Image.open(self.ctx.assets / "templates" / "tier_result.png") as button:
            self.ctx.image.paste(button, (975, 665))
        self.manager.read_tier = Mock(side_effect=["", "강등"])
        self.manager.start()
        self.tick(0.6)
        self.assertEqual(self.ctx.keys, [])
        self.tick(0.5)
        self.assertEqual(self.ctx.notifications, ["감독모드 강등"])
        self.assertEqual(len(self.ctx.keys), 1)

    def test_retention_alert_once_per_match_and_in_final_report(self):
        from fc_manager.manager_vision import BUTTONS, Recognition
        from fc_manager.windows_ocr import parse_tier

        def show(name, text=""):
            button = next(b for b in BUTTONS if b.file == name)
            self.manager._act(Recognition(button, 10, 20, parse_tier([text])), self.ctx.image)

        self.manager.start(limit=2)
        show("skip")
        show("tier_popup", "잔류 확정")
        show("tier_result", "마스터 1부 잔류")
        self.assertEqual(self.ctx.notifications, ["감독모드 잔류"])
        self.assertEqual(self.manager.run_count, 1)
        show("click_1")
        show("skip")
        show("tier_result", "마스터 1부 잔류")
        self.assertEqual(self.ctx.notifications, ["감독모드 잔류", "FC 감독모드 설정 2판 완료"])
        self.assertIn("승급 0회 · 강등 0회 · 잔류 2회", self.ctx.messages[-1])
        self.assertEqual(self.manager.run_count, 2)

    def test_tier_alert_resets_for_new_match_even_if_result_was_missed(self):
        from fc_manager.manager_vision import BUTTONS, Recognition
        m = self.manager
        m.start()
        tier = next(b for b in BUTTONS if b.file == "tier_result")
        lobby = next(b for b in BUTTONS if b.file == "click_1")
        m._act(Recognition(tier, 10, 20, "승급"), self.ctx.image)
        m._act(Recognition(tier, 10, 20, "승급"), self.ctx.image)
        m._act(Recognition(lobby, 10, 20), self.ctx.image)
        m._act(Recognition(tier, 10, 20, "강등"), self.ctx.image)
        self.assertEqual(self.ctx.notifications, ["감독모드 승급", "감독모드 강등"])
        m.stop()
        self.assertIn("승급 1회 · 강등 1회", self.ctx.messages[-1])

    def test_unreadable_tier_saves_and_reports_evidence_before_advancing(self):
        frame = np.zeros((759, 1296, 3), dtype=np.uint8)
        put_label(frame, p.TIERRESULT)
        self.ctx.image = client(frame)
        with Image.open(self.ctx.assets / "templates" / "tier_result.png") as button:
            self.ctx.image.paste(button, (975, 665))
        self.ctx.report = Mock()
        self.manager.read_tier = Mock(return_value="")
        self.manager.start()
        self.tick(0.6)
        for _ in range(5):
            self.tick(0.5)
        self.assertEqual(len(self.ctx.keys), 1)
        self.assertNotIn("감독모드 승급", self.ctx.notifications)
        reason, screenshot = self.ctx.report.call_args.args
        self.assertIn("판독 실패", reason)
        self.assertTrue(screenshot.is_file())

    def test_window_loss_during_sampling_and_stable_resume(self):
        m = self.manager
        m.start(limit=1)
        self.tick(0.51)
        self.ctx.interrupted = True
        self.tick(3.51)
        self.assertTrue(m.paused)
        self.assertIsNone(m.pending)
        self.ctx.interrupted = False
        self.tick(0.16)
        self.tick(1.51)
        self.assertFalse(m.paused)
        self.tick(0.31)
        self.assertIsNotNone(m.pending)
        self.tick(3.51)
        self.assertFalse(m.running)
        self.assertEqual(self.ctx.keys, ["space"])

    def test_park_minimum_league_resync_and_unreadable_stop(self):
        m = self.manager
        m.confirm_rank(3000)
        m.start(parking=True, target=3100, minimum=2950)
        m._park_result("league")
        self.assertIsNone(m.current_rank)
        self.assertFalse(m.resync)
        m._park_result(10)
        self.assertTrue(m.resync)
        m.read_rank = lambda _: 2990
        self.assertTrue(m._lobby(self.ctx.image))
        self.assertFalse(m._lobby(self.ctx.image))
        self.assertEqual(m.current_rank, 2990)
        m._park_result(-40)
        self.assertTrue(m.finish_after)
        self.assertTrue(m.toggle_finish())
        m._finish_match()
        self.assertIn("주차 최저점수 도달", self.ctx.messages[-1])
        m.confirm_rank(3000)
        m.start(parking=True, target=3100)
        m._park_result(None)
        self.assertTrue(m.finish_after)
        self.assertIsNone(m.current_rank)
        m._finish_match()
        self.assertIn("주차 점수 판독 실패", self.ctx.messages[-1])

    def test_stalled_lobby_warns_once_and_new_action_recovers(self):
        m = self.manager
        m.start()
        from fc_manager.manager_vision import BUTTONS

        lobby = next(b for b in BUTTONS if b.file == "click_1")
        for when in (1, 4, 17, 20):
            self.now = when
            m._progress(lobby, self.ctx.image)
        self.assertEqual(self.ctx.notifications, ["FC 감독모드 멈춤 감지"])
        self.assertEqual(len(list((m.stats.diagnostics / "captures").glob("stuck*.png"))), 1)
        m._progress(BUTTONS[2], self.ctx.image)
        self.assertIn("FC 감독모드 정상 작동 재개", self.ctx.notifications)

    def test_expired_rank_rejected_before_run_and_reservation_is_reversible(self):
        m = self.manager
        m.confirm_rank(3000)
        self.now = 301
        with self.assertRaises(ValueError):
            m.start(parking=True, target=3200)
        self.assertFalse(m.running)
        m.start()
        self.assertTrue(m.toggle_finish())
        self.assertFalse(m.toggle_finish())

    def test_unrestricted_foreground_blocks_sensitive_actions_on_other_apps(self):
        from fc_manager.manager import ResultSampling
        from fc_manager.manager_vision import BUTTONS, REWARD, Recognition

        m = self.manager
        m.start()
        self.ctx.game = SimpleNamespace(captured_game=lambda: False)
        m.read_rank, m.on_lobby, m.read_tier = Mock(), Mock(), Mock()
        m._act(Recognition(BUTTONS[0], 10, 20, "승급"), self.ctx.image)
        self.assertFalse(self.ctx.keys)
        self.assertFalse(self.ctx.notifications)
        self.assertEqual(m._tier(self.ctx.image), "")
        m.read_tier.assert_not_called()
        lobby = next(b for b in BUTTONS if b.file == "click_1")
        m._act(Recognition(lobby, 10, 20), self.ctx.image)
        m.on_lobby.assert_not_called()
        self.assertEqual(self.ctx.keys, [(10, 20)])
        m.parking = m.resync = True
        m._act(Recognition(lobby, 10, 20), self.ctx.image)
        m.read_rank.assert_not_called()
        self.assertEqual(self.ctx.keys, [(10, 20)])
        m._act(Recognition(REWARD, 10, 20), self.ctx.image)
        self.assertIsNone(m.pending)
        m.pending = ResultSampling()
        m._sample_result(self.ctx.image, reference_frame(self.ctx.image))
        self.assertFalse(m.stats.total["Count"])
        self.assertIsNone(m.pending)
        m._stall("대기", self.ctx.image)
        self.assertFalse((m.stats.diagnostics / "captures").exists())

    def test_champions_rank_boundaries(self):
        for points in (999, 10000):
            with self.assertRaises(ValueError):
                self.manager.confirm_rank(points)
        for points in (1000, 9999):
            self.manager.confirm_rank(points)
            self.assertEqual(self.manager.starting_rank, points)

    def test_legacy_daily_records_and_csv_backup(self):
        path = self.ctx.data / "stats.json"
        path.write_text(json.dumps({"Date": "2024-01-01", "TodayCount": 2, "TotalCount": 6}))
        stats = MatchStats(self.ctx.data, self.ctx.log)
        self.assertEqual(stats.total["Unclassified"], 6)
        self.assertEqual(stats.daily["2024-01-01"]["Unclassified"], 2)
        sampledir = stats.diagnostics / "result_samples"
        sampledir.mkdir(parents=True)
        with (sampledir / "samples.csv").open("w", newline="") as f:
            writer = csv.writer(f)
            writer.writerows(
                [
                    ["time", "result", "file"],
                    ["2024-01-02 00:00", "win", "1.png"],
                    ["2024-01-02 00:00", "win", "1.png"],
                ]
            )
        stats = MatchStats(self.ctx.data, self.ctx.log)
        self.assertEqual(stats.daily["2024-01-02"]["Win"], 1)
        stats.register(None, self.ctx.image)
        self.assertEqual(stats.total["Count"], 7)
        self.assertEqual(json.loads(path.with_suffix(".json.bak").read_text())["TotalCount"], 6)

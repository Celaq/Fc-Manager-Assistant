"""Anonymous static UI fixtures for the faded-score reward-summary regression."""

import base64
import csv
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

import numpy as np
from PIL import Image

from fc_manager import manager_vision as vision
from fc_manager.manager import Manager
from fc_manager.manager_stats import MatchStats, record
from fc_manager.runtime import assets_directory
from tests.test_manager import client, scoreboard


# Only fixed UI words and the three digit glyphs, independently captured from
# the game. No full screenshot, account, date, score or personal record.
LABELS = (
    (514, 208, 77, 18, True, 'AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAgAAEAAAEIAEIgBOfQBCEICSaAeADEviDMYQkNgBEQAJBOIaQxARgDkQgCE0QnvkABoEI/BEIwsIQAAAIAQQAQEgAAODHIIAAH/gJfwCGCAQQEAQgAQjAEIDgP4IAJAAB4AEQAAAPAAQgAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA'),
    (503, 291, 59, 19, False, 'AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA/AcE4UMAGAAgMAgY4scAAIFBgB8gBgAIDAKEADEAApAQEAaIATDAnGA+IAz4fwPEAQFhAAAAAAAABAPgAACAHxgYYDAACAZjwAABAUAQEAAGCAwAgkEAMIAfABDwAYAAAAAAAAAAAAAAAAAAAAAA'),
    (950, 289, 43, 25, False, 'AAAAAAAAAAAAAAAAAAAAAAAwAAAAA4AD8P84AB6A/8cB8ADAAw7gHwAecIDnAfD4gx9+gMcfPMADfuAgABB4BwMAAOB5GP7/nwfH8P//HBAGAAAAAAAAAAAAAAD4B8D/D/D/AP5/wAEOcAADBnCAAxhwgAMcwIAPH+D/B/g/AP8/ABgAAAAA'),
    (1013, 289, 25, 25, False, 'AAAAAAAAAAAAAAAwwP9hgP/DAHCAAcAAA8DhB4DHD4APGIA7MIDjYYADwwADhAEAAAAAAADA/w+A/x8AAzAABmAADMAA+P8B8P8DAAAAAA=='),
)
DIGITS = {
    'loss': 'AAAAAAAA4AH4A/gHvAccDx4ODg4ODg4ODg4ODg4ODg4ODhwOHA+8B/gH+AMAAAAA',
    'draw': 'AAAAAAAAgADAAfAB+AH4AeAAwADAAMAAwADAAOABwADAAMAAwADAAMAAwAAAAAAA',
    'win': 'AAAAAAAA8AH4A/wHHAccDwAOAAcAB4AD4APgBwAHAA4ADgwODg4cB/wH+AMAAAAA',
}


def mask(encoded, h, w):
    return np.unpackbits(np.frombuffer(base64.b64decode(encoded), np.uint8),
                         bitorder='little')[:h * w].reshape(h, w).astype(bool)


def reward(outcome, score=None):
    image = np.asarray(client(scoreboard(*score))).copy() if score else np.full((720, 1280, 3), 20, np.uint8)
    for x, y, w, h, dark, encoded in LABELS:
        area = image[y:y + h, x:x + w]
        area[:] = 245 if dark else 20
        area[mask(encoded, h, w)] = 25 if dark else 180
    if outcome:
        image[290:314, 997:1013][mask(DIGITS[outcome], 24, 16)] = 180
    return Image.fromarray(image)


class RewardVisionTests(unittest.TestCase):
    def read(self, image):
        return vision.read_reward_result(vision.reference_frame(image))

    def test_explicit_points_classify_faded_scores_without_inventing_goals(self):
        for outcome in ('win', 'draw', 'loss'):
            reading = self.read(reward(outcome))
            self.assertEqual((reading.outcome, reading.score), (outcome, None))

    def test_missing_anchors_partial_digits_and_unrelated_screens_are_unknown(self):
        for x, y, w, h, _, _ in LABELS:
            image = reward('win')
            image.paste((20, 20, 20), (x, y, x + w, y + h))
            self.assertIsNone(self.read(image))
        self.assertIsNone(self.read(reward(None)))
        self.assertIsNone(self.read(Image.new('RGB', (1280, 720), (0, 230, 70))))
        image = reward('win')
        image.paste((20, 20, 20), (997, 300, 1013, 314))
        self.assertIsNone(self.read(image))

    def test_points_and_score_must_agree(self):
        for outcome, score in (('win', (3, 1)), ('draw', (2, 2)), ('loss', (0, 2))):
            reading = self.read(reward(outcome, score))
            self.assertEqual((reading.outcome, reading.score), (outcome, score))
        self.assertIsNone(self.read(reward('loss', (3, 1))))

    def test_resized_reward_uses_the_client_frame_and_specific_result_context(self):
        with assets_directory() as assets:
            detector = vision.Detector(assets)
            image = reward('draw')
            with Image.open(assets / 'templates/reward_next.png') as button:
                image.paste(button, (980, 674))
            for size in ((1280, 720), (1920, 1080), (2560, 1440)):
                resized = image.resize(size, Image.Resampling.LANCZOS)
                self.assertEqual(self.read(resized).outcome, 'draw')
                match = detector.detect(resized, vision.reference_frame(resized), 10, {})
                self.assertIsNotNone(match)
                self.assertEqual(match.button, vision.REWARD)


class RewardManagerTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.assets = self.enterContext(assets_directory())
        self.image = reward('draw')
        with Image.open(self.assets / 'templates/reward_next.png') as button:
            self.image.paste(button, (980, 674))
        self.now = 0
        self.ctx = SimpleNamespace(data=self.root, assets=self.assets, capture=lambda: self.image,
            log=Mock(), notify=Mock(), game=SimpleNamespace(captured_game=lambda: True),
            stop_requested=lambda: False, click=Mock(), key=Mock())
        self.manager = Manager(self.ctx, clock=lambda: self.now)
        self.manager.start(limit=1)

    def tick(self, time):
        self.now = time
        self.manager.tick()

    def act(self, name, image):
        button = next(b for b in vision.BUTTONS if b.file == name)
        self.manager._act(vision.Recognition(button, 10, 20), image)

    def test_points_only_result_counts_once_and_honors_limit(self):
        self.tick(0.6)
        self.assertIsNotNone(self.manager.pending)
        self.tick(4.2)
        self.assertFalse(self.ctx.key.called)
        self.tick(4.5)
        self.assertEqual(self.manager.run_count, 1)
        self.assertEqual(self.manager.stats.total, record({'Count': 1, 'Draw': 1}))
        self.ctx.key.assert_called_once_with('space')
        self.assertFalse(self.manager.running)
        self.tick(10)
        self.assertEqual(self.manager.stats.total['Count'], 1)

    def test_unfinished_match_waits_before_generic_confirm_but_not_forever(self):
        frame = Image.new('RGB', (1280, 720))
        self.act('s', frame)
        self.ctx.key.reset_mock()
        self.act('click_3', frame)
        self.assertFalse(self.ctx.click.called)
        self.now = 1.9
        self.act('click_3', frame)
        self.assertFalse(self.ctx.click.called)
        self.now = 2.1
        self.act('click_3', frame)
        self.ctx.click.assert_called_once_with(10, 20)

    def test_later_transition_does_not_erase_a_readable_same_match_result(self):
        from tests.test_result_recovery import lobby
        self.act('s', self.image)
        self.act('click_3', self.image)
        self.now = 2.1
        self.act('click_3', self.image)
        self.now = 5
        self.act('click_3', Image.new('RGB', (1280, 720)))
        self.act('click_1', lobby([]))
        self.assertEqual(self.manager.stats.total, record({'Count': 1, 'Draw': 1}))

    def test_pause_clears_wait_and_previous_result_evidence(self):
        frame = Image.new('RGB', (1280, 720))
        self.act('s', frame)
        self.act('click_3', frame)
        self.now = 2.1
        self.act('click_3', self.image)
        self.manager._pause()
        self.now = 5
        self.act('click_3', frame)
        self.assertEqual(self.ctx.click.call_count, 1)
        self.assertIsNone(self.manager.result_evidence)

    def test_conflicting_points_are_not_overridden_by_the_score(self):
        self.image = reward('loss', (3, 1))
        with Image.open(self.assets / 'templates/reward_next.png') as button:
            self.image.paste(button, (980, 674))
        self.tick(0.6)
        for time in np.arange(4.2, 8.2, 0.3):
            self.tick(time)
        self.assertEqual(self.manager.stats.total, record({'Count': 1}))
        self.assertEqual(self.manager.run_count, 1)
        self.ctx.key.assert_called_once_with('space')

    def test_reward_appearing_during_confirm_wait_is_sampled_before_input(self):
        self.image = Image.new('RGB', (1280, 720))
        with Image.open(self.assets / 'templates/click_3.png') as button:
            self.image.paste(button, (600, 440))
        self.act('s', self.image)
        self.tick(0.6)
        self.assertFalse(self.ctx.click.called)
        self.assertIsNotNone(self.manager.confirm_wait)
        self.image = reward('win')
        with Image.open(self.assets / 'templates/reward_next.png') as button:
            self.image.paste(button, (980, 674))
        self.tick(1)
        self.assertIsNotNone(self.manager.pending)
        self.assertFalse(self.ctx.click.called)
        self.tick(4.6)
        self.tick(4.9)
        self.assertEqual(self.manager.stats.total['Win'], 1)
        self.assertEqual(self.manager.stats.total['Unclassified'], 0)

    def test_parking_view_change_with_conflicting_score_stays_unknown_without_crashing(self):
        from tests.test_manager import point_frame
        self.manager.stop()
        self.manager.confirm_rank(3000)
        self.manager.start(parking=True, target=3500, limit=1)
        self.tick(0.6)
        self.tick(4.2)
        self.tick(4.5)
        self.image = client(point_frame(12))  # Legacy view: readable 2:1, versus cached draw.
        with Image.open(self.assets / 'templates/reward_next.png') as button:
            self.image.paste(button, (980, 674))
        self.tick(4.8)
        self.tick(5.2)
        self.assertEqual(self.manager.stats.total, record({'Count': 1}))
        self.assertFalse(self.manager.running)
        self.assertEqual(MatchStats(self.root, Mock()).total, record({'Count': 1}))

    def test_conflicting_reward_and_lobby_remain_unknown_after_restart(self):
        from tests.test_result_recovery import lobby
        self.act('s', self.image)
        self.act('click_3', self.image)
        self.now = 2.1
        self.act('click_3', self.image)
        self.act('click_1', lobby(['loss']))
        self.assertEqual(self.manager.stats.total, record({'Count': 1}))
        self.assertEqual(MatchStats(self.root, Mock()).total, record({'Count': 1}))

    def test_disappearing_prompt_starts_a_new_wait_when_it_returns(self):
        prompt = Image.new('RGB', (1280, 720))
        with Image.open(self.assets / 'templates/click_3.png') as button:
            prompt.paste(button, (600, 440))
        self.image = prompt
        self.act('s', self.image)
        self.tick(0.6)
        self.image = Image.new('RGB', (1280, 720))
        self.tick(1)
        self.image = prompt
        self.tick(20)
        self.assertFalse(self.ctx.click.called)
        self.tick(22.1)
        self.ctx.click.assert_called_once()

    def test_alternating_generic_button_variants_share_one_bounded_wait(self):
        image = Image.new('RGB', (1280, 720))
        self.act('s', image)
        for i in range(8):
            self.now = i * 0.4
            self.act('click_2' if i % 2 else 'click_3', image)
        self.assertEqual(self.ctx.click.call_count, 1)

    def test_readable_frame_survives_later_unreadable_live_samples(self):
        self.act('s', self.image)
        self.tick(0.6)
        self.image = reward(None)
        with Image.open(self.assets / 'templates/reward_next.png') as button:
            self.image.paste(button, (980, 674))
        for time in np.arange(4.2, 8.2, 0.3):
            self.tick(time)
        self.assertEqual(self.manager.stats.total, record({'Count': 1}))
        folder = self.manager.stats.diagnostics / 'result_samples'
        with (folder / 'samples.csv').open(encoding='utf-8-sig', newline='') as file:
            row = next(csv.DictReader(file))
        with Image.open(folder / row['file']) as saved:
            self.assertEqual(vision.read_reward_result(vision.reference_frame(saved)).outcome, 'draw')
        self.assertEqual(MatchStats(self.root, Mock()).total, record({'Count': 1, 'Draw': 1}))


class RewardRecoveryTests(unittest.TestCase):
    def test_saved_rewards_repair_once_and_reject_conflicts_and_missing_evidence(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            folder = root / '오류확인용_보내기/result_samples'
            folder.mkdir(parents=True)
            images = [reward('win'), reward('draw'), reward('loss'),
                      reward('loss', (2, 0)), reward(None)]
            table = io.StringIO(newline='')
            writer = csv.writer(table)
            writer.writerow(('time', 'session', 'today', 'total', 'result', 'file'))
            for i, image in enumerate(images, 1):
                name = f'Result_20261201_120000_match{i:04d}_unclassified.png'
                image.save(folder / name)
                writer.writerow(('2026-12-01 12:00:00', i, i, i, 'unclassified', name))
            index = folder / 'samples.csv'
            index.write_text(table.getvalue(), encoding='utf-8-sig', newline='')
            total = record({'Count': 5})
            stats_path = root / 'stats.json'
            stats_path.write_text(json.dumps({'Date': '2026-12-01',
                'DailyHistory': {'2026-12-01': total},
                **{'Total' + key: value for key, value in total.items()},
                **{'Today' + key: value for key, value in total.items()}}))
            original = stats_path.read_bytes()
            first = MatchStats(root, Mock())
            self.assertEqual(first.total, record({'Count': 5, 'Win': 1, 'Draw': 1, 'Loss': 1}))
            self.assertEqual(first.session['Count'], 0)
            second = MatchStats(root, Mock())
            self.assertEqual(second.total, first.total)
            self.assertEqual(len(second.corrections), 3)
            self.assertTrue(any(p.read_bytes() == original for p in (first.diagnostics / 'repairs').glob('*.json')))
            with index.open(encoding='utf-8-sig', newline='') as file:
                self.assertEqual([r['result'] for r in csv.DictReader(file)],
                                 ['win', 'draw', 'loss', 'unclassified', 'unclassified'])

import base64
import csv
import io
import json
import os
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import zlib

import numpy as np
from PIL import Image

from fc_manager import manager_vision as vision
from fc_manager.manager import Manager
from fc_manager.manager_stats import MatchStats, record
from fc_manager.manager_vision import BUTTONS, Recognition, reference_frame
from fc_manager.runtime import assets_directory


# Only static game UI glyphs; no nickname, account data or full private screenshots.
HEADER_MASK = 'AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAH4AAQQIQPgAAAAYAABhBJ8nIBFACAEAAACEEWSQgMwAAQDABwACSohBAhEYBACAEAD/BBmECUMg8MMPGAAAAAAAIgDwBwIA/AOAgR8+huAHAAgAAACAEEAIAYIQQDAAgBAAYgBhAghmAAEAAEIAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=='
GLYPHS = {
    'win': 'AAAAAAAAAACAAMAA4AF4DxgG/A/8D+AD+AcYBvAHAAAAAAAAAAAAAAAA',
    'draw': 'AAAAAAAAAAAAAPAPMAwwDPAPAAAAAMABgAGAAYABAAAAAAAAAAAAAAAA',
    'loss': 'AAAAAAAAAAAACPAa+BpQGlAeUB5QGvgaeBoAGgAaAAAAAAAAAAAAAAAA',
}
PALETTE = {'win': (7, 244, 104), 'draw': (206, 206, 200), 'loss': (87, 87, 83)}
FIELDS = ('time', 'session', 'today', 'total', 'result', 'file')


def mask(encoded, shape):
    data = np.frombuffer(base64.b64decode(encoded), dtype=np.uint8)
    return np.unpackbits(data, bitorder='little')[:np.prod(shape)].reshape(shape).astype(bool)


def lobby(sequence, *, header=True, letters=True, glyphs=None):
    image = np.full((720, 1280, 3), (15, 30, 32), dtype=np.uint8)
    if header:
        area = image[92:108, 174:272]
        area[:] = 245
        area[mask(HEADER_MASK, (16, 98))] = 25
    for slot in range(10):
        x = 212 + round(slot * 19.5)
        result = sequence[slot] if slot < len(sequence) else None
        image[245:287, x:x + 19] = PALETTE.get(result, (44, 68, 70))
        if result and letters:
            glyph_x = 214 + round(slot * 19.5)
            image[256:277, glyph_x:glyph_x + 16][mask((glyphs or GLYPHS)[result], (21, 16))] = (
                (245, 245, 240) if result == 'loss' else (15, 25, 20))
    return Image.fromarray(image)


class LobbyResultTests(unittest.TestCase):
    def read(self, image):
        self.assertTrue(hasattr(vision, 'read_lobby_result'), 'lobby outcome reader is missing')
        return vision.read_lobby_result(reference_frame(image))

    def test_latest_tile_overrides_earlier_results(self):
        for result in GLYPHS:
            image = lobby(['loss', 'win', 'draw', result])
            reading = self.read(image)
            self.assertEqual((reading.outcome, reading.played), (result, 4))

    def test_empty_strip_wrong_header_and_missing_glyph_are_unknown(self):
        for image in (lobby([]), lobby(['win'], header=False), lobby(['win'], letters=False),
                      Image.new('RGB', (1280, 720))):
            self.assertIsNone(self.read(image))

    def test_gaps_and_corrupt_last_letter_are_rejected(self):
        self.assertIsNone(self.read(lobby(['win', None, 'loss'])))
        image = lobby(['draw'])
        image.paste((0, 0, 0), (216, 258, 230, 274))
        self.assertIsNone(self.read(image))

    def test_resized_lobby_is_read_in_client_coordinates(self):
        original = lobby(['draw', 'loss', 'win'])
        for size in ((1280, 720), (1920, 1080), (2560, 1440)):
            reading = self.read(original.resize(size, Image.Resampling.LANCZOS))
            self.assertIsNotNone(reading, size)
            self.assertEqual(reading.outcome, 'win')

    def test_subpixel_glyph_variants_are_checked_as_real_letters(self):
        variants = {
            'win': 'AAAAAAAAAACAAMAB4AN4DzgM/B/4H+AD8AcwDvAHAAAAAAAAAAAAAAAA',
            'draw': 'AAAAAAAAAAAAAPAHEAQQBPAHAAAAAMABgACAAIAAAAAAAAAAAAAAAAAA',
            'loss': 'AAAAAAAAAAAACPgL+At4C3gPeA94C/gLeAsACwAIAAAAAAAAAAAAAAAA',
        }
        reading = self.read(lobby(['loss', 'win', 'draw'], glyphs=variants))
        self.assertIsNotNone(reading)
        self.assertEqual((reading.outcome, reading.played), ('draw', 3))

    def test_obscured_last_tile_cannot_be_mistaken_for_an_empty_slot(self):
        image = lobby(['loss', 'win'])
        image.paste((44, 68, 70), (236, 248, 239, 253))
        self.assertIsNone(self.read(image))


class ResultStatsTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.log = Mock()

    def old_records(self):
        folder = self.root / '오류확인용_보내기/result_samples'
        folder.mkdir(parents=True)
        images = [lobby(['win']), lobby(['draw']), lobby(['loss']), lobby([])]
        rows = []
        for number, image in enumerate(images, 1):
            day = '2026-12-01' if number < 3 else '2026-12-02'
            total = (1, 2, 5, 6)[number - 1]
            today = (1, 2, 2, 3)[number - 1]
            name = f"Result_{day.replace('-', '')}_120000_match{total:04d}_unclassified.png"
            image.save(folder / name)
            rows.append([day + ' 12:00:00', number, today, total, 'unclassified', name])
        table = io.StringIO(newline='')
        writer = csv.writer(table); writer.writerow(FIELDS); writer.writerows(rows)
        index = folder / 'samples.csv'
        index.write_text(table.getvalue(), encoding='utf-8-sig', newline='')
        daily = {'2026-12-01': record({'Count': 3, 'Win': 1}),
                 '2026-12-02': record({'Count': 3, 'Loss': 1})}
        total = record({'Count': 6, 'Win': 1, 'Loss': 1})
        data = {'Date': '2026-12-02', 'DailyHistory': daily,
                **{'Total' + key: value for key, value in total.items()},
                **{'Today' + key: value for key, value in daily['2026-12-02'].items()}}
        (self.root / 'stats.json').write_text(json.dumps(data), encoding='utf-8')
        return index

    def test_explicit_outcome_does_not_invent_a_score(self):
        stats = MatchStats(self.root, self.log)
        self.assertEqual(stats.register(None, lobby(['loss']), outcome='loss'), 'loss')
        self.assertEqual((stats.total['Count'], stats.total['Loss'], stats.total['Unclassified']), (1, 1, 0))
        table = stats.diagnostics / 'point_samples/point_samples.csv'
        with table.open(encoding='utf-8-sig', newline='') as file:
            row = next(csv.DictReader(file))
        self.assertNotIn('0:1', row['match_score'])
        self.assertIn('스코어', row['match_score'])
        with self.assertRaises(ValueError):
            stats.register((2, 1), lobby(['win']), outcome='loss')
        self.assertEqual(stats.total['Count'], 1)

    def test_startup_repair_is_backed_up_count_preserving_and_idempotent(self):
        index = self.old_records()
        original_stats = (self.root / 'stats.json').read_bytes()
        original_csv = index.read_bytes()
        stats = MatchStats(self.root, self.log)
        self.assertEqual(stats.total, record({'Count': 6, 'Win': 2, 'Draw': 1, 'Loss': 2}))
        self.assertEqual(stats.session['Count'], 0)
        self.assertEqual(stats.daily['2026-12-01']['Count'], 3)
        self.assertEqual(stats.daily['2026-12-02']['Count'], 3)
        self.assertEqual(stats.daily['2026-12-01']['Draw'], 1)
        self.assertEqual(stats.daily['2026-12-02']['Loss'], 2)
        backups = list((stats.diagnostics / 'repairs').glob('*'))
        self.assertTrue(any(path.read_bytes() == original_stats for path in backups))
        self.assertTrue(any(path.read_bytes() == original_csv for path in backups))
        with index.open(encoding='utf-8-sig', newline='') as file:
            self.assertEqual([row['result'] for row in csv.DictReader(file)], ['win', 'draw', 'loss', 'unclassified'])
        again = MatchStats(self.root, self.log)
        self.assertEqual(again.total, stats.total)
        again.register((0, 0), lobby([]))
        self.assertEqual(MatchStats(self.root, self.log).total,
                         record({'Count': 7, 'Win': 2, 'Draw': 2, 'Loss': 2}))

    def test_csv_failure_resumes_without_double_applying_aggregate_repair(self):
        index = self.old_records()
        original = index.read_bytes()
        self.assertTrue(hasattr(MatchStats, '_write_sample_index'))
        with patch.object(MatchStats, '_write_sample_index', side_effect=OSError('disk full')):
            first = MatchStats(self.root, self.log)
        self.assertEqual(first.total['Unclassified'], 1)
        self.assertEqual(index.read_bytes(), original)
        second = MatchStats(self.root, self.log)
        self.assertEqual(second.total, first.total)
        with index.open(encoding='utf-8-sig', newline='') as file:
            self.assertEqual(sum(row['result'] == 'unclassified' for row in csv.DictReader(file)), 1)

    def test_inconsistent_existing_aggregates_are_not_changed(self):
        index = self.old_records()
        path = self.root / 'stats.json'
        data = json.loads(path.read_text())
        data['TotalUnclassified'], data['TotalWin'] = 0, 5
        path.write_text(json.dumps(data))
        before, original_csv = path.read_bytes(), index.read_bytes()
        stats = MatchStats(self.root, self.log)
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(index.read_bytes(), original_csv)
        self.assertEqual(stats.total['Unclassified'], 0)

    def test_primary_failure_after_repair_restores_corrected_backup(self):
        self.old_records()
        first = MatchStats(self.root, self.log)
        (self.root / 'stats.json').write_text('broken')
        restored = MatchStats(self.root, self.log)
        self.assertEqual(restored.total, first.total)
        self.assertEqual(restored.total['Unclassified'], 1)

    def test_failed_stats_commit_does_not_change_csv_or_counters(self):
        index = self.old_records()
        original_stats = (self.root / 'stats.json').read_bytes()
        original_index = index.read_bytes()
        with patch.object(MatchStats, '_save', side_effect=OSError('disk full')):
            stats = MatchStats(self.root, self.log)
        self.assertEqual(stats.total['Unclassified'], 4)
        self.assertEqual((self.root / 'stats.json').read_bytes(), original_stats)
        self.assertEqual(index.read_bytes(), original_index)
        self.assertEqual(MatchStats(self.root, self.log).total['Unclassified'], 1)

    def test_atomic_save_uses_one_calendar_day_snapshot(self):
        stats = MatchStats(self.root, self.log)
        history = {'2026-12-01': record({'Count': 1}), '2026-12-02': record({'Count': 2})}
        with patch('fc_manager.manager_stats.day_key', side_effect=['2026-12-01', '2026-12-02']):
            stats._save(record({'Count': 3}), history, {})
        data = json.loads((self.root / 'stats.json').read_text('utf-8-sig'))
        self.assertEqual(data['TodayCount'], data['DailyHistory'][data['Date']]['Count'])

    def test_interrupted_backup_sync_is_completed_before_csv_reconciliation(self):
        from fc_manager import manager_stats as module
        index = self.old_records()
        original = index.read_bytes()
        atomic = module.atomic_text
        def interrupted(path, value):
            if path == self.root / 'stats.json.bak':
                raise OSError('interrupted after primary commit')
            return atomic(path, value)
        with patch.object(module, 'atomic_text', side_effect=interrupted):
            first = MatchStats(self.root, self.log)
        self.assertEqual(first.total['Unclassified'], 1)
        self.assertEqual(index.read_bytes(), original)
        second = MatchStats(self.root, self.log)
        backup = json.loads((self.root / 'stats.json.bak').read_text('utf-8-sig'))
        self.assertEqual(backup['TotalUnclassified'], 1)
        self.assertEqual(len(backup['ResultCorrections']), 3)
        (self.root / 'stats.json').write_text('broken')
        self.assertEqual(MatchStats(self.root, self.log).total, second.total)

    def test_backup_snapshot_never_borrows_an_unknown_from_a_future_match(self):
        index = self.old_records()
        name = 'Result_20261202_120000_match0011_unclassified.png'
        lobby(['win']).save(index.parent / name)
        table = io.StringIO(newline='')
        writer = csv.writer(table); writer.writerow(FIELDS)
        writer.writerow(['2026-12-02 12:00:00', 1, 11, 11, 'unclassified', name])
        index.write_text(table.getvalue(), encoding='utf-8-sig', newline='')
        original = index.read_bytes()
        counters = record({'Count': 10, 'Win': 9})
        backup = {'DailyHistory': {'2026-12-02': counters},
                  **{'Total' + key: value for key, value in counters.items()}}
        (self.root / 'stats.json.bak').write_text(json.dumps(backup))
        (self.root / 'stats.json').write_text('broken')
        stats = MatchStats(self.root, self.log)
        self.assertEqual(stats.total, counters)
        self.assertEqual(stats.corrections, {})
        self.assertEqual(index.read_bytes(), original)

    def test_partial_old_original_snapshots_are_not_trusted(self):
        index = self.old_records()
        original_stats = (self.root / 'stats.json').read_bytes()
        original_csv = index.read_bytes()
        repairs = self.root / '오류확인용_보내기/repairs'
        repairs.mkdir()
        (repairs / 'stats-before-result-repair.json').write_bytes(b'partial')
        (repairs / 'samples-before-result-repair.csv').write_bytes(b'partial')
        stats = MatchStats(self.root, self.log)
        self.assertEqual(stats.total['Unclassified'], 1)
        self.assertTrue(any(path.read_bytes() == original_stats for path in repairs.glob('*')))
        self.assertTrue(any(path.read_bytes() == original_csv for path in repairs.glob('*')))

    def test_snapshot_publish_failure_preserves_both_originals_for_retry(self):
        index = self.old_records()
        original_stats, original_csv = (self.root / 'stats.json').read_bytes(), index.read_bytes()
        replace = os.replace
        def interrupted(source, destination):
            if Path(destination).parent.name == 'repairs':
                raise OSError('snapshot publication interrupted')
            return replace(source, destination)
        with patch('fc_manager.manager_stats.os.replace', side_effect=interrupted):
            first = MatchStats(self.root, self.log)
        self.assertEqual(first.total['Unclassified'], 4)
        self.assertEqual((self.root / 'stats.json').read_bytes(), original_stats)
        self.assertEqual(index.read_bytes(), original_csv)
        self.assertEqual(MatchStats(self.root, self.log).total['Unclassified'], 1)

    def test_oversized_png_header_is_skipped_without_blocking_startup(self):
        index = self.old_records()
        with index.open(encoding='utf-8-sig', newline='') as file:
            first = next(csv.DictReader(file))
        def chunk(kind, data):
            return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data) & 0xffffffff)
        header = struct.pack('>IIBBBBB', 40000, 40000, 8, 2, 0, 0, 0)
        (index.parent / first['file']).write_bytes(b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', header) + chunk(b'IEND', b''))
        stats = MatchStats(self.root, self.log)
        self.assertEqual((stats.total['Count'], stats.total['Unclassified']), (6, 2))


class ResultFlowTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.assets = self.enterContext(assets_directory())
        self.ctx = SimpleNamespace(data=self.root, assets=self.assets, log=Mock(), notify=Mock(),
            game=SimpleNamespace(captured_game=lambda: True), stop_requested=lambda: False,
            key=Mock(), click=Mock())
        self.now = 0
        self.manager = Manager(self.ctx, clock=lambda: self.now)
        self.manager.start()

    def act(self, name, image, x=10, y=20):
        button = next(button for button in BUTTONS if button.file == name)
        self.manager._act(Recognition(button, x, y), image)

    def test_lobby_result_uses_outcome_and_stops_before_next_game_at_limit(self):
        self.manager.limit = 1
        self.act('s', lobby([]))
        self.act('click_1', lobby(['loss', 'draw']), 100, 200)
        self.assertEqual((self.manager.run_count, self.manager.stats.session['Draw']), (1, 1))
        self.assertFalse(self.manager.running)
        self.assertNotIn((100, 200), [call.args for call in self.ctx.click.call_args_list])
        self.ctx.notify.assert_called_once()

    def test_preconfirm_evidence_is_saved_before_click_and_kept_for_unknown_result(self):
        source = Image.new('RGB', (1280, 720), (123, 45, 67))
        self.act('s', source)
        path = self.manager.stats.diagnostics / 'captures/match-result-before-confirm.png'
        def clicked(x, y):
            if (x, y) == (10, 20):
                self.assertTrue(path.is_file())
                with Image.open(path) as saved:
                    self.assertEqual(saved.getpixel((100, 100)), (123, 45, 67))
        self.ctx.click.side_effect = clicked
        self.act('click_3', source)
        self.assertFalse(path.exists())
        self.now = 2.1
        self.act('click_3', source)
        self.ctx.click.assert_called_once_with(10, 20)
        self.act('click_1', lobby([]), 100, 200)
        folder = self.manager.stats.diagnostics / 'result_samples'
        with (folder / 'samples.csv').open(encoding='utf-8-sig', newline='') as file:
            row = next(csv.DictReader(file))
        with Image.open(folder / row['file']) as saved:
            self.assertEqual(saved.getpixel((100, 100)), (123, 45, 67))
        self.assertEqual(row['result'], 'unclassified')

    def test_evidence_from_another_app_is_not_saved(self):
        self.act('s', lobby([]))
        self.ctx.game.captured_game = lambda: False
        self.act('click_3', lobby([]))
        self.assertFalse((self.manager.stats.diagnostics / 'captures/match-result-before-confirm.png').exists())

    def test_expired_or_previous_match_evidence_is_not_reused(self):
        source = Image.new('RGB', (1280, 720), (123, 45, 67))
        empty = lobby([])
        self.act('s', source)
        self.act('click_3', source)
        self.now = 2.1
        self.act('click_3', source)
        self.assertIsNotNone(self.manager.result_evidence)
        self.now = 93
        self.act('click_1', empty)
        self.act('s', empty)
        self.act('click_1', empty)
        folder = self.manager.stats.diagnostics / 'result_samples'
        with (folder / 'samples.csv').open(encoding='utf-8-sig', newline='') as file:
            rows = list(csv.DictReader(file))
        self.assertEqual(len(rows), 2)
        for row in rows:
            with Image.open(folder / row['file']) as saved:
                self.assertEqual(saved.getpixel((100, 100)), empty.getpixel((100, 100)))

    def test_known_lobby_outcome_keeps_its_own_evidence_and_counts_once(self):
        source = Image.new('RGB', (1280, 720), (123, 45, 67))
        current = lobby(['win'])
        self.act('s', source)
        self.act('click_3', source)
        self.now = 2.1
        self.act('click_3', source)
        self.act('click_1', current)
        self.act('click_1', current)
        self.assertEqual((self.manager.run_count, self.manager.stats.total['Win']), (1, 1))
        folder = self.manager.stats.diagnostics / 'result_samples'
        with (folder / 'samples.csv').open(encoding='utf-8-sig', newline='') as file:
            row = next(csv.DictReader(file))
        self.assertEqual(row['result'], 'win')
        with Image.open(folder / row['file']) as saved:
            self.assertEqual(saved.getpixel((100, 100)), current.getpixel((100, 100)))

    def test_return_to_unchanged_lobby_does_not_count_an_aborted_match(self):
        unchanged = lobby(['loss', 'win'])
        self.act('click_1', unchanged)
        self.act('s', Image.new('RGB', (1280, 720)))
        self.act('click_1', unchanged)
        self.assertEqual(self.manager.run_count, 0)
        self.assertEqual(self.manager.stats.total['Count'], 0)

    def test_successive_lobby_results_record_each_outcome_once(self):
        sequence = []
        for result in ('win', 'draw', 'loss'):
            self.act('s', Image.new('RGB', (1280, 720)))
            sequence.append(result)
            self.act('click_1', lobby(sequence))
        stats = self.manager.stats
        self.assertEqual(self.manager.run_count, 3)
        self.assertEqual([stats.total[key] for key in ('Count', 'Win', 'Draw', 'Loss', 'Unclassified')], [3, 1, 1, 1, 0])

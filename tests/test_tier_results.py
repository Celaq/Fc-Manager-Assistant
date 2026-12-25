"""Anonymous UI glyph fixtures for end-of-season match recovery."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
from PIL import Image

from fc_manager import manager_vision as v, manager_patterns as p
from fc_manager.manager import Manager, ResultEvidence
from fc_manager.manager_stats import record
from fc_manager.runtime import assets_directory
from tests.test_result_recovery import lobby, mask
from tests.test_reward_results import reward

# Static Korean labels and isolated numeric glyphs, not account screenshots.
STATIC = 'AAAAAAAAAAAAAAAAAAAAAAAAAwCAHwAA0AAYgAD8AQH4BvADAiAIBMA1wDEQAGMgAO4BAMEA+IEBcA/wHwIAAASAewAAEAD/IQBcA/hBAICAAOAaQBgCAAQEANAAfhgAICAAgAYAAAAAAAAAAAAAAAAAAAAAAA=='
GLYPHS = ('AAAAw+FYJD8MBAIAAA==', 'AACA4WAwGAwGAwEAAA==', 'AADgGQw+sdjswwAAAA==')
DRAW_WIDE = 'AAAAAAAAAADAAOAA+AD4AOAA4ADgAOAA4ADgAOAA4ADgAOAA4ADgAOAA4AAAAAAA'


def tier():
    frame = np.full((759, 1296, 3), 20, dtype=np.uint8)
    x,y,w,h,encoded = p.TIERRESULT
    frame[y:y+h,x:x+w][mask(encoded,(h,w))] = 180
    frame[405:449,700:1006] = (4,147,245)
    region = frame[382:396,700:767]
    region[mask(STATIC,(14,67))] = 180
    for off, glyph in zip((0,25,51), GLYPHS):
        region[:,off:off+7][mask(glyph,(14,7))] = 180
    return Image.fromarray(frame[31:751,8:1288])


class TierVisionTests(unittest.TestCase):
    def test_wider_one_point_glyph_is_read_without_loosening_other_checks(self):
        im = reward('draw', (1,1))
        a = np.asarray(im).copy()
        area = a[290:314,997:1013]
        area[:] = 20
        area[mask(DRAW_WIDE,(24,16))] = 180
        self.assertEqual(v.read_reward_result(v.reference_frame(Image.fromarray(a))), v.RewardResult('draw',(1,1)))

    def test_tier_summary_reads_three_explicit_counts(self):
        self.assertEqual(v.read_tier_tally(v.reference_frame(tier())), (4,1,5))
        a = np.asarray(tier()).copy()
        a[351:365,699:708] = 20  # remove the 승 label, not a digit
        self.assertIsNone(v.read_tier_tally(v.reference_frame(Image.fromarray(a))))
        self.assertIsNone(v.read_tier_tally(v.reference_frame(reward('draw'))))

    def test_lobby_tally_and_single_increment(self):
        baseline = v.read_lobby_result(v.reference_frame(lobby(['win']*4+['draw']+['loss']*4)))
        self.assertEqual(baseline.tally,(4,1,4))
        self.assertEqual(v.tier_match_outcome(baseline,(4,1,5)), 'loss')
        self.assertEqual(v.tier_match_outcome(baseline,(5,1,4)), 'win')
        self.assertEqual(v.tier_match_outcome(baseline,(4,2,4)), 'draw')
        self.assertIsNone(v.tier_match_outcome(baseline,(5,0,5)))
        self.assertIsNone(v.tier_match_outcome(baseline,(4,1,4)))
        self.assertIsNone(v.tier_match_outcome(None,(4,1,5)))


class TierManagerTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.now = 0
        self.ctx = SimpleNamespace(data=self.root, assets=self.enterContext(assets_directory()),
            log=Mock(), notify=Mock(), game=SimpleNamespace(captured_game=lambda: True),
            stop_requested=lambda:False, click=Mock(), key=Mock())
        self.manager = Manager(self.ctx, clock=lambda:self.now)
        self.manager.start()

    def act(self,name,image):
        button=next(b for b in v.BUTTONS if b.file==name)
        self.manager._act(v.Recognition(button,10,20,'잔류' if name=='tier_result' else ''),image)

    def test_tier_finish_recovers_one_result_and_does_not_double_count(self):
        self.act('click_1',lobby(['win']*4+['draw']+['loss']*4))
        self.act('s',Image.new('RGB',(1280,720)))
        self.act('tier_result',tier())
        self.act('tier_result',tier())
        self.assertEqual(self.manager.stats.total,record({'Count':1,'Loss':1}))
        self.assertEqual(self.manager.run_results,[dict(outcome='loss',score=None)])

    def test_pause_discards_pre_match_tally(self):
        self.act('click_1',lobby(['win']*4+['draw']+['loss']*4))
        self.act('s',Image.new('RGB',(1280,720)))
        self.manager._pause()
        self.act('tier_result',tier())
        self.assertEqual(self.manager.stats.total,record({'Count':1}))

    def test_explicit_result_conflicting_with_tier_stays_unknown(self):
        self.act('click_1',lobby(['win']*4+['draw']+['loss']*4))
        self.act('s',Image.new('RGB',(1280,720)))
        self.manager.result_evidence = ResultEvidence(reward('win',(2,1)),self.now,'보상',
                                                      v.RewardResult('win',(2,1)))
        self.act('tier_result',tier())
        self.assertEqual(self.manager.stats.total,record({'Count':1}))

    def test_tier_alone_stays_unknown(self):
        self.act('s',Image.new('RGB',(1280,720)))
        self.act('tier_result',tier())
        self.assertEqual(self.manager.stats.total,record({'Count':1}))

if __name__ == '__main__':
    unittest.main()

import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock,patch
import numpy as np
from automation.task_index import identity_overlap,_refresh
from automation.rename import GridPositionError


class ContinuityTests(unittest.TestCase):
    def driver(self,total):
        d=Mock();d.stage=dict(run_id='test',cats=[dict(instance_id=str(i),verification={}) for i in range(total)])
        d.screen.side_effect=lambda name:np.full((720,1280,3),1,dtype=np.uint8)
        d.recognizer.page.return_value='cattery'
        return d

    def page(self,start):
        return ([dict(slot=i) for i in range(12)],[str(i) for i in range(start,start+12)])

    def exercise(self,d,pages,same=False):
        with tempfile.TemporaryDirectory() as tmp,patch('automation.task_index.RUNS',Path(tmp)),\
             patch('automation.task_index.scroll_cattery_to_top'),patch('automation.task_index.align_cattery_grid'),\
             patch('automation.task_index.restore_rename_grid'),patch('automation.task_index.same_grid_order',side_effect=same if isinstance(same,list) else None,return_value=same),\
             patch('automation.task_index._read_page',side_effect=pages),patch('automation.task_index.record_digest',return_value='verified'):
            return _refresh(d)

    def test_gap_is_backtracked_before_publication(self):
        d=self.driver(24)
        # First drag skips a row; retry returns to a proven overlapping page.
        self.exercise(d,[self.page(0),self.page(16),self.page(8),self.page(12)])
        self.assertEqual(len(d.stage['cats']),24)
        self.assertEqual([r['overlap'] for r in d.stage['pages']],[0,4,8])
        self.assertEqual(d.stage['pages'][1]['scroll_step'],74)
        d.publish_stage.assert_called_once()

    def test_missing_instances_never_publish_partial_index(self):
        d=self.driver(16);original=copy.deepcopy(d.stage)
        with self.assertRaisesRegex(GridPositionError,'12.*13.*14.*15'):
            self.exercise(d,[self.page(0)],same=[True])
        self.assertEqual(d.stage,original);d.publish_stage.assert_not_called()

    def test_unrecoverable_gap_has_bounded_retries(self):
        d=self.driver(32);original=copy.deepcopy(d.stage)
        with self.assertRaisesRegex(GridPositionError,'连续性'):
            self.exercise(d,[self.page(0),self.page(16),self.page(16),self.page(16)])
        self.assertEqual(d.stage,original);d.publish_stage.assert_not_called()

    def test_exact_identity_overlap_not_count_or_species(self):
        self.assertEqual(identity_overlap(list(range(12)),list(range(8,20))),4)
        self.assertEqual(identity_overlap(list(range(12)),list(range(16,28))),0)
        self.assertEqual(identity_overlap(list(range(12)),list(range(12))),12)

    def test_navigation_replays_verified_short_drag(self):
        from automation.rename import Renamer
        nav=Renamer.__new__(Renamer);nav.stage=dict(run_id='test',pages=[{},dict(scroll_step=74)])
        nav.current_page=None;nav.device=Mock();nav.recognizer=Mock()
        nav._check_stop=Mock();nav._enter_cattery=Mock()
        with patch('automation.rename.scroll_cattery_to_top'),patch('automation.rename.cv2.imread'),\
             patch('automation.rename.restore_rename_grid'),patch('automation.rename.same_grid_order',return_value=True):
            nav._move_to_page(1)
        nav.device.swipe.assert_called_once_with(1180,450,1180,376,duration=850)

    def test_already_selected_exact_identity_needs_no_scroll(self):
        from automation.task_index import locate
        d=Mock();d.cats={'C':dict(nickname='名字',cat_id='steel')}
        d.recognizer.page.return_value='cattery'
        d.recognizer.ocr.nickname.return_value=dict(consistent=True,value='名字')
        with patch('automation.task_index.candidates',return_value=[dict(value='steel',inliers=80),dict(value='other',inliers=4)]),\
             patch('automation.task_index.refresh') as refresh:
            self.assertIs(locate(d,'C'),d.screen.return_value)
        refresh.assert_not_called();d.device.swipe.assert_not_called();d.device.click.assert_not_called()


if __name__=='__main__':unittest.main()

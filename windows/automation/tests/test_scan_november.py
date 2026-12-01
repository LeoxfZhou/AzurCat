import unittest
import tempfile
from pathlib import Path
from unittest.mock import Mock, patch
import cv2
import numpy as np
from automation.recognition import ROOT, Recognizer
from automation.device import visible_grid_items
from automation.task_vision import talent_id
from automation.portrait import require_known


class NovemberRegressionTests(unittest.TestCase):
    def test_canonical_votes_and_conflicting_known_talents(self):
        ocr=Mock()
        talents={'observer':{'name':'飓风观测士·新手'},'eye':{'name':'飓风之眼'}}
        ocr.consensus.return_value=dict(value='飓风观测士·新手',consistent=False,
            readings=['飓风观测士·新手','愿风观测士·新手','颶风观测士·新手'])
        self.assertEqual(talent_id(ocr,None,None,talents),'observer')
        ocr.consensus.return_value['readings']=['飓风观测士·新手','颶风观测士·新手','飓风之眼']
        with self.assertRaises(ValueError):talent_id(ocr,None,None,talents)
        ocr.consensus.return_value['readings']=['愿风观测士·新手']*3
        with self.assertRaises(ValueError):talent_id(ocr,None,None,talents)

    def test_dictionary_collision_is_not_a_vote(self):
        ocr=Mock();ocr.consensus.return_value=dict(value='飓风之眼',consistent=True)
        with self.assertRaises(ValueError):
            talent_id(ocr,None,None,{'a':{'name':'飓风之眼'},'b':{'name':'颶风之眼'}})

    def test_white_avatar_requires_nameplate_not_only_texture(self):
        image=np.zeros((100,100,3),dtype=np.uint8)
        image[:,::2]=255
        r=Mock();r.grid.return_value=[dict(bounds=[0,0,88,85],nickname={'value':'','confidence':0})]
        self.assertEqual(visible_grid_items(r,image),[])
        r.grid.return_value[0]['nickname']=dict(value='奥拉夫喵',confidence=.8)
        self.assertEqual(len(visible_grid_items(r,image)),1)


    def test_unknown_portrait_cannot_enter_fixed_growth_workflow(self):
        with patch('automation.portrait.candidates',return_value=[{'value':'bella','inliers':14},{'value':'bonny','inliers':11}]):
            with self.assertRaisesRegex(ValueError,'新猫'):require_known(None)

    def test_current_read_failure_recaptures_without_scrolling(self):
        from automation.scan_training import capture_current
        with tempfile.TemporaryDirectory() as temp:
            scanner=Mock();scanner.stage={};scanner.run_dir=Path(temp)
            scanner.recognizer.page.return_value='talents'
            scanner._capture.side_effect=lambda name: np.zeros((720,1280,3),dtype=np.uint8)
            with patch('automation.scan_training.page_talents',side_effect=ValueError('读数冲突')):
                with self.assertRaisesRegex(ValueError,'读数冲突'):
                    capture_current(scanner,{'slot':6},3)
            self.assertEqual(scanner._capture.call_count,3)
            scanner.device.swipe.assert_not_called()
            self.assertEqual(len(scanner.stage['unresolved_talents']['attempts']),3)


if __name__=='__main__':unittest.main()

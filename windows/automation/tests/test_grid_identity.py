import unittest
import cv2
import numpy as np
from automation.device import grid_overlap
from unittest.mock import Mock, patch

class GridIdentityTests(unittest.TestCase):
    def test_same_portrait_different_names_never_overlap(self):
        before = np.zeros((720,1280,3), dtype=np.uint8)
        after = np.zeros_like(before)
        rng = np.random.default_rng(14)
        avatar = rng.integers(0,256,(63,63,3),dtype=np.uint8)
        for image in (before,after):
            for y in (143,291,439):
                for x in (735,859,990,1118):
                    image[y+12:y+75,x+12:x+75] = avatar
        def item(name, score=1):
            return {'cat_id':{'value':'bishamaru'},'nickname':{'value':name,'confidence':score}}
        first=[item(str(i)) for i in range(12)]
        other=[item(str(i+12)) for i in range(12)]
        self.assertEqual(grid_overlap(before,after,12,12,first,other),0)
        overlap=first[8:]+other[:8]
        self.assertEqual(grid_overlap(before,after,12,12,first,overlap),4)
        overlap[0]=item('8',.3)
        self.assertEqual(grid_overlap(before,after,12,12,first,overlap),0)

class LevelRecoveryTests(unittest.TestCase):
    def test_tight_crop_recovers_but_conflicting_numbers_block(self):
        from unittest.mock import Mock
        from automation.recognition import TextRecognizer
        ocr=TextRecognizer.__new__(TextRecognizer)
        def variants(words):return [[{'text':word}] for word in words]
        ocr.variants=Mock(side_effect=[variants(['U','1V29','LV29']),variants(['LV29','LV29','LV:29'])])
        value=ocr.level(None)
        self.assertTrue(value['consistent']);self.assertEqual(value['value'],'LV.29')
        ocr.variants=Mock(side_effect=[variants(['LV28','1V29','LV29']),variants(['LV29','LV29','LV:29'])])
        self.assertFalse(ocr.level(None)['consistent'])


class ScanNavigationTests(unittest.TestCase):

    def test_waits_out_unknown_frame_without_clicking(self):
        from automation.device import Scanner
        worker = Scanner.__new__(Scanner)
        worker.recognizer = Mock()
        worker.recognizer.page.side_effect = ['unknown', 'cattery']
        worker.recognizer.upside_down_cattery.return_value = False
        worker.recognizer.cattery_count.return_value = (60, 70)
        worker.device = Mock()
        worker.device.is_cat_rest_reward.return_value = False
        worker.device.is_google_play_prompt.return_value = False
        worker._contains = Mock(return_value=False)
        worker._capture = Mock(side_effect=['loading', 'ready'])
        worker.enter_cattery()
        worker.device.click.assert_not_called()

    def test_conflicting_counts_never_become_the_scan_total(self):
        from automation.device import Scanner
        worker = Scanner.__new__(Scanner)
        worker.stage = {}
        worker.recognizer = Mock()
        worker.recognizer.page.return_value = 'cattery'
        worker.recognizer.cattery_count.side_effect = [(60,70),(56,70)]
        worker._capture = Mock()
        with self.assertRaisesRegex(RuntimeError, '无法一致'):
            worker._confirmed_count('first')
        self.assertEqual(worker.stage['count_readings'], [(60,70),(56,70)])

    def test_failed_overlap_retries_shorter_drag_before_accepting(self):
        from pathlib import Path
        from automation.device import Scanner
        worker = Scanner.__new__(Scanner)
        worker.run_dir = Path('unused')
        worker.device, worker.recognizer = Mock(), Mock()
        worker._return_to_previous_page = Mock()
        worker._capture = Mock(return_value='recovered')
        worker._overlap = Mock(side_effect=[0, 8])
        items = list(range(12))
        with patch('automation.device.save_image'), patch('automation.device.align_cattery_grid'), \
                patch('automation.device.same_grid_order', return_value=False), \
                patch('automation.device.visible_grid_items', return_value=items):
            result = worker._new_page('skipped', 'last proven', items, 2, 8, 148)
        self.assertEqual(result, ('recovered', items, 8, 74))
        worker.device.swipe.assert_called_once_with(1180,450,1180,376,duration=850)

    def test_disconnected_page_stops_after_two_shorter_drags(self):
        from pathlib import Path
        from automation.device import Scanner
        worker = Scanner.__new__(Scanner)
        worker.run_dir = Path('unused')
        worker.device, worker.recognizer = Mock(), Mock()
        worker._return_to_previous_page = Mock()
        worker._capture = Mock(return_value='still disconnected')
        worker._overlap = Mock(return_value=0)
        items = list(range(12))
        with patch('automation.device.save_image'), patch('automation.device.align_cattery_grid'), \
                patch('automation.device.same_grid_order', return_value=False), \
                patch('automation.device.visible_grid_items', return_value=items):
            with self.assertRaisesRegex(RuntimeError, '无法证实相邻页连续'):
                worker._new_page('skipped', 'last proven', items, 2, 8, 148)
        self.assertEqual(worker.device.swipe.call_count, 2)

    def test_device_does_not_treat_a_failed_maa_click_as_success(self):
        from automation.device import Device
        device = Device.__new__(Device)
        device.stop_event = None
        device.controller = Mock()
        job = device.controller.post_click.return_value.wait.return_value
        job.status.done, job.status.succeeded = True, False
        with self.assertRaisesRegex(RuntimeError, '点击失败'):
            device.click(100, 210)


class ResumeHoleTests(unittest.TestCase):
    def test_resume_reads_only_missing_positions_and_keeps_keys(self):
        from unittest.mock import Mock,patch
        from pathlib import Path
        from automation.device import Scanner
        def row(page,slot,key=None):
            result=dict(page=page,slot=slot,cat_id={'value':'bishamaru'},nickname={'value':str(page*4+slot)})
            if key:result['scan_key']='run-'+str(key).zfill(4)
            return result
        saved=[row(0,0,1),row(0,2,2)]+[row(1,i,i+3) for i in range(4)]
        worker=Scanner.__new__(Scanner)
        worker.stage=dict(cats=saved,pages=[{},{}],expected_count=8)
        worker.resume_count=6;worker.run_id='run';worker.run_dir=Path('unused')
        worker.device=Mock();worker.recognizer=Mock();worker.recognizer.page.return_value='cattery'
        worker.device.screenshot.return_value=np.zeros((720,1280,3),dtype=np.uint8)
        worker.enter_cattery=Mock();worker._save=Mock()
        worker._detail=Mock(side_effect=lambda item,page:item.update(current_evidence={'verified':True}))
        with patch('automation.device.scroll_cattery_to_top'),patch('automation.device.align_cattery_grid'),\
             patch('automation.device.restore_grid_position'),patch('automation.device.cv2.imread'),\
             patch('automation.device.same_grid_order',side_effect=[True,True,False]),\
             patch('automation.device.grid_overlap',return_value=0),\
             patch('automation.device.visible_grid_items',side_effect=[[row(0,i) for i in range(4)],[row(1,i) for i in range(4)]]),\
             patch('automation.device.audit_record',return_value={'status':'passed'}),\
             patch('automation.device.audit_stage'):
            result=worker.run()
        self.assertEqual(result['status'],'complete',result.get('error'))
        self.assertEqual([(c.args[1],c.args[0]['slot']) for c in worker._detail.call_args_list],[(0,1),(0,3)])
        self.assertEqual(len({r['scan_key'] for r in result['cats']}),8)
        self.assertEqual(result['cats'][0]['scan_key'],'run-0001')
        self.assertEqual([(r['page'],r['slot']) for r in result['cats']],[(p,i) for p in range(2) for i in range(4)])

if __name__ == '__main__':unittest.main()

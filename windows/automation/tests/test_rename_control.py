import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from automation.rename import Renamer, NameRejected, NameCooldown, rename_grid_offset
from automation.nickname_rules import safe_name


class RenameControlTests(unittest.TestCase):
    def test_swallowed_selection_retries_and_still_checks_identity(self):
        r=Renamer.__new__(Renamer);r.stop_event=threading.Event()
        row=dict(instance_id='CAT1',page=0,slot=0,cat_id={'value':'steel'},nickname={'value':'目标'})
        r.stage=dict(run_id='test',cats=[row]);r.device=Mock();r.recognizer=Mock()
        r._move_to_page=Mock();r._capture=Mock(return_value='image')
        r.recognizer.page.return_value='cattery'
        r.recognizer.grid_slot.return_value=dict(cat_id={'value':'steel'},bounds=[735,143,88,85])
        r.recognizer.ocr.nickname.side_effect=[dict(value='上只',consistent=True),dict(value='目标',consistent=True)]
        good=[dict(value='steel',inliers=80),dict(value='other',inliers=3)]
        bad=[dict(value='other',inliers=80),dict(value='steel',inliers=3)]
        with patch('automation.rename.cv2.imread',return_value='baseline'),patch('automation.rename.restore_rename_grid'),patch('automation.rename.same_grid_order',return_value=True),patch('automation.rename.portrait_candidates',side_effect=[bad,good]):
            r._verify_position(dict(id='CAT1',current='目标'))
        self.assertEqual(r.device.click.call_count,2)
        r.device.reset_mock();r.recognizer.ocr.nickname.side_effect=None
        r.recognizer.ocr.nickname.return_value=dict(value='上只',consistent=True)
        with patch('automation.rename.cv2.imread',return_value='baseline'),patch('automation.rename.restore_rename_grid'),patch('automation.rename.same_grid_order',return_value=True),patch('automation.rename.portrait_candidates',return_value=bad):
            with self.assertRaisesRegex(RuntimeError,'三次'):r._verify_position(dict(id='CAT1',current='目标'))
        self.assertEqual(r.device.click.call_count,3)

    def test_clipped_renamed_grid_aligns_with_visible_avatars(self):
        import numpy as np
        reference = np.random.default_rng(3).integers(0,256,(720,1280,3),dtype=np.uint8)
        current = np.roll(reference,-118,axis=0)
        self.assertEqual(rename_grid_offset(reference, current), -118)
        with self.assertRaises(RuntimeError):
            rename_grid_offset(reference, current * 0)

    def worker(self):
        worker = Renamer.__new__(Renamer)
        worker.mode = 'batch'
        worker.stop_event = threading.Event()
        worker.plans = [{'id': 'CAT0003', 'current': '旧名字', 'target': '航参装B1'},
                        {'id': 'CAT0004', 'current': '其他名字', 'target': '战司伤C2'}]
        worker.journal = {'items': [], 'status': 'running'}
        worker.history_path = Path('test-only.json')
        worker._save = Mock()
        worker._capture = Mock()
        worker._verify_position = Mock()
        worker.device = Mock()
        return worker

    def test_stop_before_start_submits_nothing(self):
        worker = self.worker()
        worker.stop_event.set()
        worker._rename_one = Mock()
        self.assertEqual(worker.run()['status'], 'stopped')
        worker._rename_one.assert_not_called()

    def test_duplicate_identity_retries_ignored_scroll_without_renaming(self):
        worker=self.worker();worker.recognizer=Mock()
        worker.recognizer.talents={}
        worker.recognizer.page.side_effect=['talents','talents','talents','talents','cattery']
        worker.recognizer.ocr.nickname.return_value={'value':'旧名字','consistent':True}
        with patch('automation.task_vision.page_talents',return_value=['a','b','c']), \
             patch('automation.task_vision.empty_slots',side_effect=[1,1,2]), \
             patch('automation.task_policy.chains',return_value={'a','b','c'}):
            worker._verify_duplicate_talents(worker.plans[0],{'a','b','c'})
        self.assertEqual(worker._capture.call_count,4)
        self.assertEqual(worker.device.swipe.call_count,5)
        self.assertEqual(worker.device.click.call_args_list[-1].args,(42,30))
        worker.device.input_text.assert_not_called()

    @patch('automation.rename.read_csv', return_value=[])
    def test_cooldown_keeps_pending_item_and_continues_other_cats(self,_):
        worker=self.worker();worker.recognizer=Mock()
        worker._is_rename_dialog=Mock(return_value=False)
        worker._rename_cooldown=Mock(return_value=True)
        worker.recognizer.page.return_value='cattery'
        worker.recognizer.ocr.nickname.return_value={'value':'旧名字','consistent':True}
        worker._rename_one=Mock(side_effect=[NameCooldown('冷却'),None])
        result=worker.run()
        self.assertEqual(result['status'],'complete')
        self.assertEqual([i['status'] for i in result['items']],['cooldown','verified'])
        self.assertEqual(result['items'][0]['target'],'航参装B1')
        self.assertEqual(result['cooldown_count'],1)
        worker.device.click.assert_called_once_with(510,453)

    @patch('automation.rename.read_csv', return_value=[])
    def test_stop_after_submission_finishes_readback_but_not_next_cat(self, _):
        worker = self.worker()
        worker._rename_one = Mock(side_effect=lambda plan: worker.stop_event.set())
        result = worker.run()
        self.assertEqual(result['status'], 'stopped')
        self.assertEqual(result['items'][0]['status'], 'verified')
        self.assertEqual(len(result['items']), 1)

    @patch('automation.rename.remember_rejection')
    @patch('automation.rename.read_csv', return_value=[])
    def test_explicit_rejection_rechecks_original_before_alias(self, *_):
        worker = self.worker()
        worker.plans = worker.plans[:1]
        attempts = []
        def attempt(plan):
            attempts.append(plan['target'])
            if len(attempts) == 1:
                worker.journal['items'][-1].update(status='rejected', rejected_names=[plan['target']])
                raise NameRejected('存在屏蔽字')
        worker._rename_one = attempt
        result = worker.run()
        self.assertEqual(attempts, ['航参装B1', '航参装乙1'])
        worker._verify_position.assert_called_once()
        self.assertEqual(result['items'][0]['status'], 'verified')

    @patch('automation.nickname_rules.rules', return_value={'replacements': {}})
    def test_known_word_boundary_replacement(self, _):
        self.assertEqual(safe_name('航参装B1'), '航参装乙1')
        self.assertEqual(safe_name('轻司伤B1'), '轻司伤B1')

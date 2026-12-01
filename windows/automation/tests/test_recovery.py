import tempfile
import copy
import json
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from automation import storage
from automation.rename import Renamer, pilot_is_valid
from automation.device import Scanner
from automation.recognition import ROOT
import cv2
import numpy as np


class RecoveryTests(unittest.TestCase):
    def resume_worker(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        directory = Path(temp.name)
        source = {'cats': [dict(cat_id={'value': species}, nickname={'value': species}, page=0, slot=i, scan_key=f"resume-{i+1:04d}")
                           for i, species in enumerate(('bella', 'steel', 'oscar'))]}
        worker = Scanner.__new__(Scanner)
        worker.stage = copy.deepcopy(source)
        worker.stage.update(cats=copy.deepcopy(source['cats'][:2]),
                            pages=[{'image': 'page00-grid.png', 'visible': 3, 'overlap': 0}],
                            expected_count=3, status='running', error='')
        worker.resume_count = 2
        worker.run_dir = directory
        worker.run_id = 'resume-test'
        worker.device = Mock()
        frame = np.random.default_rng(7).integers(0, 256, (720, 1280, 3), dtype=np.uint8)
        cv2.imwrite(str(directory / 'page00-grid.png'), frame)
        worker.device.screenshot.return_value = frame
        worker.recognizer = Mock()
        worker.recognizer.page.return_value = 'cattery'
        worker.enter_cattery = Mock()
        worker._detail = Mock(side_effect=lambda row,page:row.update(current_evidence={'verified':True}))
        worker._save = Mock()
        worker._capture = Mock()
        return worker, copy.deepcopy(source['cats'][:3])

    def test_resume_skips_saved_instances_but_rejects_changed_order(self):
        for changed in (False, True):
            with self.subTest(changed=changed):
                worker, visible = self.resume_worker()
                if changed:
                    visible[0]['cat_id']['value'] = 'steel'
                with patch('automation.device.scroll_cattery_to_top'), \
                        patch('automation.device.align_cattery_grid'), \
                        patch('automation.device.visible_grid_items', return_value=visible), \
                        patch('automation.device.audit_record', return_value={'status': 'passed'}), \
                        patch('automation.device.audit_stage'):
                    result = worker.run()
                self.assertEqual(result['status'], 'failed' if changed else 'complete')
                self.assertEqual(worker._detail.call_count, 0 if changed else 1)
                self.assertEqual(len(result['cats']), 2 if changed else 3)
                worker.device.close.assert_called_once()

    def test_restore_preserves_current_inventory_and_rejects_bad_backup(self):
        rows = [dict(instance_id='CAT0001', cat_id='steel', nickname='测试甲',
                     initial_talent_ids='command_submarine_1 + helm_small_1 + special_fire'),
                dict(instance_id='CAT0002', cat_id='oscar', nickname='测试乙',
                     initial_talent_ids='command_battleship_2 + command_cruiser_1 + gunnery_main_1')]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'inventory.csv'
            with patch.object(storage, 'INVENTORY', path):
                storage.save_inventory(rows[:1])
                original = path.read_bytes()
                storage.save_inventory(rows[:2])
                second = path.read_bytes()
                name = storage.inventory_backups()[0]['name']
                self.assertEqual(storage.restore_inventory(name), 1)
                self.assertEqual(path.read_bytes(), original)
                self.assertTrue(any((path.parent / b['name']).read_bytes() == second
                                    for b in storage.inventory_backups()))
                for name in ('../inventory.csv', 'invalid.csv'):
                    with self.assertRaises(ValueError):
                        storage.restore_inventory(name)
                bad = path.with_name(path.name + '.backup-bad')
                bad.write_text('wrong,fields\nx,y\n', encoding='utf-8')
                with self.assertRaises(ValueError):
                    storage.restore_inventory(bad.name)
                self.assertEqual(path.read_bytes(), original)

    def test_batch_stops_on_uncertain_submission_and_releases_device(self):
        worker = Renamer.__new__(Renamer)
        worker.mode = 'batch'
        worker.plans = [{'id': 'CAT0001', 'current': 'old1', 'target': 'new1'},
                        {'id': 'CAT0002', 'current': 'old2', 'target': 'new2'}]
        worker.journal = {'items': [], 'status': 'running'}
        worker._save = Mock()
        worker._capture = Mock()
        worker.device = Mock()

        def fail_after_submit(plan):
            worker.journal['items'][-1]['status'] = 'submitted'
            raise RuntimeError('readback disconnected')

        worker._rename_one = Mock(side_effect=fail_after_submit)
        with patch('automation.rename.read_csv', return_value=[]):
            result = worker.run()
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['items'][0]['status'], 'result_unknown')
        self.assertEqual(len(result['items']), 1)
        worker.device.close.assert_called_once()

    def test_device_change_invalidates_input_pilot(self):
        self.assertFalse(pilot_is_valid({'device_serial': 'emulator-5556',
                                        'input_profile': 'maa-post-input-text-v1'}, 'emulator-5558'))


if __name__ == '__main__':
    unittest.main()

import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch, Mock
import cv2
import numpy as np
from automation.device import grid_scroll_shift,restore_grid_position,same_grid_order
from automation.recognition import ROOT
from automation.rename import Renamer
from automation import task_runtime as runtime


class TaskSafetyTests(unittest.TestCase):
    def test_lodge_scroll_starts_inside_card_and_requires_motion(self):
        from automation.task_device import TaskDevice
        d=TaskDevice.__new__(TaskDevice);d.device=Mock();d.run=Mock()
        image=np.zeros((720,1280,3),dtype=np.uint8)
        d.words=Mock(return_value=[dict(box=[670,430,100,20],text='猫名')])
        d.screen=Mock(return_value=image.copy())
        self.assertFalse(d.scroll_lodge(image,True))
        d.device.swipe.assert_called_once_with(720,380,720,260,800)
        d.screen.return_value=np.full_like(image,100)
        self.assertTrue(d.scroll_lodge(image,True))

    def test_lodge_scroll_clamps_one_pixel_boundary(self):
        from automation.task_device import TaskDevice
        d=TaskDevice.__new__(TaskDevice);d.device=Mock();d.run=Mock()
        image=np.zeros((720,1280,3),dtype=np.uint8)
        d.words=Mock(return_value=[dict(box=[673,359,95,18],text='战巡兼辅A4')])
        d.screen=Mock(return_value=np.full_like(image,100))
        self.assertTrue(d.scroll_lodge(image,True))
        d.device.swipe.assert_called_once_with(720,309,720,190,800)

    def test_lodge_readback_waits_out_toast_without_clicking(self):
        from automation.task_device import TaskDevice
        from automation.task_runtime import Assistance
        d=TaskDevice.__new__(TaskDevice);d.device=Mock();d.run=Mock();d.screen=Mock()
        d.left_names=Mock(side_effect=[Assistance('toast'),Assistance('toast'),[{'text':'猫名字'}]])
        with patch('automation.task_device.time.sleep'):
            self.assertEqual(d.verified_lodge_names(None),{'猫名字'})
        d.device.click.assert_not_called()
        self.assertEqual(d.screen.call_count,2)

    def test_lodge_rechecks_only_first_eight_nonmax_candidates(self):
        from automation.task_device import TaskDevice
        d=TaskDevice.__new__(TaskDevice);d.run=Mock()
        keys=['full']+[str(i) for i in range(12)]
        d.run.ctx={'targets':keys};d.stage={'cats':[dict(instance_id=k) for k in keys]}
        d.cats={k:dict(nickname=k) for k in keys}
        d.facts={k:dict(level=30 if k=='full' else 20) for k in keys}
        d.select=Mock();d.nav=Mock();d.nav._enter_cattery.side_effect=RuntimeError('stop before lodge UI')
        with self.assertRaisesRegex(RuntimeError,'stop before'):d.lodge()
        self.assertEqual([c.args[0] for c in d.select.call_args_list],[str(i) for i in range(8)])


    def test_preview_never_consumes_and_skips_targets_without_materials(self):
        from automation.task_device import TaskDevice
        from automation.task_policy import settings
        d=TaskDevice.__new__(TaskDevice)
        d.stage={'cats':[]}
        d.cats={'target':dict(id='target',cat_id='steel',nickname='target',grade='A'),
                'material':dict(id='material',cat_id='justice',nickname='material',grade='C')}
        d.facts={'target':dict(level=20,locked=True),'material':dict(level=1,locked=False)}
        d.run=Mock();d.run.config=settings({});d.run.directory=Path('unused');d.run.journal={}
        d.run.ctx=dict(targets=['target'],selected=['target'],protected=['target'],signature={})
        d.device=Mock(serial='test');d.select=Mock();d.skill=Mock();d.feed_one=Mock()
        with patch('automation.task_device.safe_write_json'):
            self.assertEqual(d.prepare_feed()['plan'],[])
            d.skill.assert_not_called();d.feed_one.assert_not_called()
            d.run.config['same_species_only']=False
            d.skill.side_effect=lambda key:d.facts[key].update(skill_level=1)
            self.assertEqual(d.prepare_feed()['plan'][0]['materials'],['material'])
            d.feed_one.assert_not_called()

    def test_small_scroll_offset_does_not_loop_below_touch_slop(self):
        baseline=np.random.default_rng(2).integers(0,256,(720,1280,3),dtype=np.uint8)
        current=np.roll(baseline,-5,axis=0)
        self.assertEqual(grid_scroll_shift(baseline,current),-5)
        device=Mock();device.screenshot.return_value=current
        self.assertIs(restore_grid_position(device,baseline),current)
        device.swipe.assert_not_called()
        self.assertTrue(same_grid_order(None,baseline,current))


    def test_missing_floor_never_opens_device(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)
            state=Mock();state.rename_stop=threading.Event();state.lock=threading.RLock()
            with patch.object(runtime,'RUNS',root),patch.object(runtime,'JOURNAL',root/'journal.json'),patch.object(runtime,'context') as context,patch.object(runtime,'configuration',return_value=dict(enabled=['talent'],reset_enabled=True,min_coins=None)):
                run=runtime.TaskRun(state,'http://127.0.0.1:1234');run.run()
                context.assert_not_called()
                self.assertEqual(run.journal['status'],'needs_assistance')
                self.assertIn('最低保留金币',run.journal['error'])

    def test_position_uses_stable_id_not_ordinal(self):
        nav=Renamer.__new__(Renamer)
        nav.stage={'cats':[dict(instance_id='CAT0099',page=7)],'run_id':'test'}
        nav._move_to_page=Mock(side_effect=RuntimeError('reached selected page'))
        with self.assertRaisesRegex(RuntimeError,'reached selected page'):
            nav._verify_position(dict(id='CAT0099'))
        nav._move_to_page.assert_called_once_with(7)
        with self.assertRaisesRegex(RuntimeError,'稳定实例'):
            nav._verify_position(dict(id='CAT0001'))

    def test_duplicate_nicknames_use_verified_instance_ids(self):
        from automation.task_device import TaskDevice
        from automation import task_device as module
        cats=[dict(id=key,cat_id='steel',nickname='同名',initial=['special_fire']) for key in ('A','B')]
        stage=dict(device_serial='test',cats=[dict(instance_id=c['id'],cat_id={'value':'steel'},nickname={'value':'同名'},initial_talents=[{'value':'special_fire'}]) for c in cats])
        run=Mock();run.ctx={'cats':cats};run.state.rename_stop=threading.Event()
        with patch.object(module,'Device') as device,patch.object(module,'Recognizer') as recognizer, \
             patch.object(module.task_actions,'unresolved',return_value=[]),patch.object(Renamer,'_enter_cattery'),patch.object(TaskDevice,'screen',return_value=None):
            device.return_value.serial='test'
            recognizer.return_value.ocr.consensus.return_value={'consistent':True,'value':'2/70'}
            driver=TaskDevice(stage,run)
            self.assertEqual([r['instance_id'] for r in driver.stage['cats']],['A','B'])
            stage['cats'][0]['instance_id']='missing'
            with self.assertRaisesRegex(runtime.Assistance,'实例事实已变化'):TaskDevice(stage,run)
            for row in stage['cats']:row.pop('instance_id',None)
            with self.assertRaisesRegex(runtime.Assistance,'无法唯一关联'):TaskDevice(stage,run)

    def test_cached_page_requires_current_pixel_verification(self):
        nav=Renamer.__new__(Renamer);nav.stage={'run_id':'test'};nav.current_page=2
        nav._check_stop=Mock();nav._enter_cattery=Mock();nav.device=Mock();nav.recognizer=Mock()
        with patch('automation.rename.cv2.imread',return_value=np.zeros((720,1280,3),dtype=np.uint8)), \
             patch('automation.rename.same_grid_order',return_value=True) as matching, \
             patch('automation.rename.scroll_cattery_to_top') as scroll:
            nav._move_to_page(2);matching.assert_called_once();scroll.assert_not_called()
        with patch('automation.rename.cv2.imread',return_value=np.zeros((720,1280,3),dtype=np.uint8)), \
             patch('automation.rename.same_grid_order',return_value=False), \
             patch('automation.rename.scroll_cattery_to_top',side_effect=RuntimeError('relocate')):
            with self.assertRaisesRegex(RuntimeError,'relocate'):nav._move_to_page(2)


if __name__=='__main__':unittest.main()

import tempfile
import copy
import threading
import hashlib
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch
from automation import task_actions
from automation.task_device import TaskDevice
from automation.task_runtime import Assistance


class ResetTransactionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        p=patch.object(task_actions,'PATH',Path(self.tmp.name)/'actions.json');p.start();self.addCleanup(p.stop)
        self.driver=TaskDevice.__new__(TaskDevice);d=self.driver
        d.device=Mock(serial='test-device');d.run=Mock(run_id='run')
        d.run.config={'reset_enabled':True,'min_coins':100000}
        d.facts={'cat':{'level':28}};d.cats={'cat':{'initial':['a','b','c']}}
        d.stage={'run_id':'scan'}
        d.screen=Mock(return_value=None)
        d.mark_training_changed=Mock();d.save_current_evidence=Mock()
        d.run.ctx={'routes':{'cat':['target']}}
        d.sync_training_readback=Mock()
        d.words=Mock(side_effect=lambda im,roi:[{'text':'重置天赋' if roi[1]==597 else '天赋重置'}])
        d.recognizer=Mock();d.recognizer.ocr.consensus.return_value={'consistent':True,'value':'是否确定重置天赋?'}
        d.current_talents=Mock(return_value=(['a','b','c'],5))
        self.clicks=[]
        def click(im,text,roi):
            # First confirmation is a preview. Only the second can spend coins.
            if roi[1]==551:self.assertEqual(task_actions.unresolved('test-device'),[])
            if roi[1]==430:self.assertEqual(len(task_actions.unresolved('test-device')),1)
            self.clicks.append((text,roi))
        d.click_text=click

    def test_second_confirmation_and_verified_readback(self):
        with patch('automation.task_device.reset_cost',return_value=3000),patch('automation.task_device.number',side_effect=[163392,163392,160392]):
            self.assertTrue(self.driver.reset_one('cat'))
        self.assertEqual(task_actions.read()[0]['status'],'verified')
        self.driver.sync_training_readback.assert_called_once_with('cat',['target'],['a','b','c'])
        self.assertEqual(len(self.clicks),3) # Open, preview confirm, final confirm.

    def test_unknown_second_dialog_never_commits(self):
        self.driver.recognizer.ocr.consensus.return_value={'consistent':False,'value':'是否确定重置天赋?'}
        with patch('automation.task_device.reset_cost',return_value=3000),patch('automation.task_device.number',return_value=163392):
            with self.assertRaises(Assistance):self.driver.reset_one('cat')
        self.assertEqual(task_actions.read(),[])

    def test_budget_rejection_cancels_without_submit(self):
        with patch('automation.task_device.reset_cost',return_value=3000),patch('automation.task_device.number',return_value=102999):
            self.assertFalse(self.driver.reset_one('cat'))
        self.driver.device.click.assert_called_once_with(496,580)
        self.assertEqual(task_actions.read(),[])

    def test_uncertain_result_stays_pending_and_cannot_repeat(self):
        with patch('automation.task_device.reset_cost',return_value=3000),patch('automation.task_device.time.sleep'),patch('automation.task_device.number',side_effect=[163392,163392]+[160000]*4):
            with self.assertRaises(Assistance):self.driver.reset_one('cat')
        self.assertEqual(len(task_actions.unresolved('test-device')),1)
        before=len(self.clicks)
        self.assertFalse(self.driver.reset_one('cat'))
        self.assertEqual(len(self.clicks),before)

    def test_reset_waits_for_delayed_balance_without_a_second_confirmation(self):
        with patch('automation.task_device.reset_cost',return_value=3000),patch('automation.task_device.time.sleep'),patch('automation.task_device.number',side_effect=[163392,163392,163392,160392]):
            self.assertTrue(self.driver.reset_one('cat'))
        self.assertEqual(len(self.clicks), 3)
        self.assertEqual(task_actions.read()[0]['status'],'verified')

    def test_pending_learn_is_classified_by_current_talents_and_points(self):
        d = self.driver
        d.cats['cat'].update(nickname='目标猫',cat_id='steel')
        d.recognizer.page.return_value='talents'
        d.words.side_effect=None
        d.words.return_value=[]
        d.recognizer.ocr.nickname.return_value={'consistent':True,'value':'目标猫'}
        d.recognizer.ocr.level.return_value={'consistent':True,'value':'LV.28'}
        for current, points, verdict in [(['b'],3,'verified'), (['a'],4,'no_effect'), (['c'],3,'submitted')]:
            with self.subTest(verdict=verdict),patch('automation.portrait.require_known',return_value='steel'):
                d.current_talents.return_value=(current,points)
                action=task_actions.submit('test-device','cat','learn',dict(before=['a'],after=['b'],points=4,scan_id='scan'))
                pending=task_actions.unresolved('test-device')[0]
                self.assertEqual(d.recover_pending_training(pending),verdict!='submitted')
                row=next(entry for entry in task_actions.read() if entry['id']==action)
                self.assertEqual(row['status'],verdict)
        self.assertEqual(self.clicks,[])
        d.device.click.assert_not_called()


class TrainingEvidenceTests(unittest.TestCase):
    def test_only_current_evidence_changes_after_training(self):
        from automation import task_device as module
        from automation.verification import record_digest,automatically_verified,VERSION
        with tempfile.TemporaryDirectory() as temporary,patch.object(module,'RUNS',Path(temporary)):
            root=Path(temporary);source=root/'task';source.mkdir()
            for pos in ('top','bottom'):(source/('C-current-'+pos+'.png')).write_bytes(pos.encode())
            row=dict(instance_id='C',cat_id={'value':'steel'},nickname={'value':'原昵称'},initial_talents=[{'value':'x1'}],page=0,slot=0,current_evidence=dict(ids=['x1'],verified=True,images={}))
            row['verification']=dict(version=VERSION,status='passed',issues=[],digest=record_digest(row))
            original=copy.deepcopy(row['initial_talents'])
            d=TaskDevice.__new__(TaskDevice);d.stage=dict(run_id='scan',cats=[row],rename_plan=dict(status='ready',items=[{}]))
            d.run=SimpleNamespace(directory=source,state=SimpleNamespace(lock=threading.RLock()))
            d.recognizer=SimpleNamespace(talents={'x2':dict(family_id='x',level=2)})
            d.mark_training_changed('C')
            self.assertFalse(row['current_evidence']['verified']);self.assertNotEqual(d.stage['rename_plan']['status'],'ready')
            d.save_current_evidence('C',['x2'])
            self.assertEqual(row['initial_talents'],original);self.assertEqual(row['nickname']['value'],'原昵称')
            self.assertTrue(automatically_verified(row));self.assertTrue(row['current_evidence']['verified'])
            self.assertEqual(row['current_evidence']['ids'],['x2'])
            for name,digest in row['current_evidence']['images'].items():self.assertEqual(hashlib.sha256((root/'scan'/name).read_bytes()).hexdigest(),digest)


class RenameEvidenceTests(unittest.TestCase):
    def test_new_name_keeps_initial_and_current_talent_evidence(self):
        import numpy as np
        from automation import rename
        from automation.verification import record_digest,automatically_verified,VERSION
        with tempfile.TemporaryDirectory() as temporary,patch.object(rename,'RUNS',Path(temporary)):
            row=dict(instance_id='C',cat_id={'value':'steel'},nickname={'value':'old'},initial_talents=[{'value':'x1'}],page=0,slot=0,
                     detail_image='old-detail.png',initial_image='old-initial.png',current_evidence=dict(ids=['x2'],verified=True,images={}))
            row['verification']=dict(version=VERSION,status='passed',issues=[],digest=record_digest(row))
            stage=dict(run_id='scan',cats=[row]);before=copy.deepcopy(row)
            plan=dict(id='C',current='old',target='new')
            rename.update_scan_nickname(stage,plan,{'consistent':True,'value':'new'},np.zeros((10,10,3),dtype=np.uint8))
            self.assertEqual(row['nickname']['value'],'new')
            for key in ('detail_image','initial_image','initial_talents','current_evidence'):
                self.assertEqual(row[key],before[key])
            self.assertTrue(automatically_verified(row))
            self.assertEqual(row['nickname_proof']['after'],'new')
            with self.assertRaises(ValueError):rename.update_scan_nickname(stage,plan,{'consistent':False,'value':'new'},None)

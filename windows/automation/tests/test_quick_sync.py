import copy
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
import cv2
from automation.device import Scanner, visible_grid_items
from automation.recognition import ROOT, Recognizer
from automation import sync_inventory as sync, task_runtime as runtime
from automation.verification import automatically_verified, record_digest, VERSION


class QuickSyncTests(unittest.TestCase):

    def test_reuse_keeps_initial_but_invalidates_current_and_checks_source(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);directory=root/'old';directory.mkdir()
            old=dict(scan_key='old-1',page=0,slot=0,cat_id={'value':'steel'},nickname={'value':'name'},
                     initial_talents=[{'value':'initial'}],instance_id='CAT0009',
                     current_evidence={'verified':True,'ids':['trained']})
            old['verification']=dict(version=VERSION,status='passed',issues=[],digest=record_digest(old))
            path=directory/'scan.json';path.write_text(json.dumps(dict(applied=True,device_serial='d',cats=[old])))
            local=dict(instance_id='CAT0009',cat_id='steel',nickname='name',initial_talent_ids='initial')
            with patch.object(sync,'RUNS',root),patch.object(sync,'INVENTORY',path),patch.object(sync,'read_csv',return_value=[local]):
                cache=sync.EvidenceCache('d')
                item=dict(scan_key='new-1',page=2,slot=3,cat_id={'value':'steel','confidence':1},nickname={'value':'name','confidence':1})
                self.assertTrue(cache.matches(item,item))
                self.assertFalse(cache.matches(item,dict(item,nickname={'value':'other','confidence':1})))
                self.assertTrue(cache.reuse(item,root/'new'))
                self.assertEqual(item['instance_id'],'CAT0009')
                self.assertEqual(item['initial_talents'],old['initial_talents'])
                self.assertFalse(item['current_evidence']['verified'])
                self.assertTrue(automatically_verified(item))
                path.write_text('{}')
                self.assertFalse(automatically_verified(item))

    def test_duplicate_local_names_never_reuse_one_instance_twice(self):
        with tempfile.TemporaryDirectory() as temporary:
            path=Path(temporary)/'inventory';path.write_text('')
            rows=[dict(instance_id=k,cat_id='steel',nickname='same',initial_talent_ids='x') for k in ('A','B')]
            with patch.object(sync,'RUNS',Path(temporary)),patch.object(sync,'INVENTORY',path),patch.object(sync,'read_csv',return_value=rows):
                self.assertFalse(sync.EvidenceCache('d').rows)

    def test_sync_failure_never_publishes_inventory(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);state=Mock();state.lock=threading.RLock();state.rename_stop=threading.Event()
            with patch.object(runtime,'RUNS',root),patch.object(runtime,'JOURNAL',root/'journal.json'),\
                 patch.object(runtime,'configuration',return_value={'enabled':['lodge']}),\
                 patch('automation.task_actions.unresolved',return_value=[]),patch.object(runtime,'signature',return_value={}),\
                 patch('automation.device.Scanner') as scanner,patch('automation.storage.save_inventory') as write:
                scanner.return_value.run.return_value=dict(status='failed',error='overlap')
                run=runtime.TaskRun(state,'http://127.0.0.1:1234')
                with self.assertRaisesRegex(runtime.Assistance,'overlap'):run.synchronize()
                self.assertTrue(scanner.call_args.kwargs['quick']);write.assert_not_called()

    def test_verified_identical_scan_schedules_sync_after_apply_without_rewriting_inventory(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);state=Mock();state.lock=threading.RLock();state.rename_stop=threading.Event()
            stage=dict(run_id='20261201-132658',status='complete',device_serial='fake',cats=[{}])
            rows=[dict(instance_id='CAT0001')]
            with patch.object(runtime,'RUNS',root),patch.object(runtime,'JOURNAL',root/'journal.json'), \
                 patch.object(runtime,'configuration',return_value={'enabled':['lodge']}), \
                 patch('automation.device_settings.selected_serial',return_value='fake'), \
                 patch('automation.task_actions.unresolved',return_value=[]), \
                 patch.object(runtime,'signature',return_value={}),patch.object(runtime,'read_csv',return_value=rows), \
                 patch.object(runtime,'refresh_scan_recommendations'),patch('automation.device.Scanner') as scanner, \
                 patch('automation.storage.reviewed_inventory',return_value=rows), \
                 patch('automation.verification.automatically_verified',return_value=True), \
                 patch('automation.storage.save_inventory') as write,patch('automation.web_sync.after_inventory') as sync:
                scanner.return_value.run.return_value=stage
                def verify_applied(run_id):
                    self.assertTrue(json.loads((root/run_id/'scan.json').read_text(encoding='utf8'))['applied'])
                sync.side_effect=verify_applied
                runtime.TaskRun(state,'http://127.0.0.1:1234').synchronize()
                write.assert_not_called()
                sync.assert_called_once_with(stage['run_id'])

    def test_feed_runs_without_second_confirmation(self):
        from automation.task_device import TaskDevice
        d=TaskDevice.__new__(TaskDevice);d.run=Mock();d.run.preview=None
        d.run.ctx=dict(signature={},targets=['A'],protected=['A'],selected=['A'])
        d.run.config={'skill_after_max':True};d.device=Mock(serial='d')
        d.cats={'A':{},'B':{}};d.facts={'A':dict(level=20,skill_level=1)}
        plan=[dict(target='A',materials=['B'])]
        d.prepare_feed=Mock(return_value=dict(plan=plan,device='d',signature={},facts={}))
        d.skill=Mock();d.feed_one=Mock()
        with patch('automation.task_device.feeding_plan',return_value=plan):d.feed()
        d.prepare_feed.assert_called_once();d.feed_one.assert_called_once_with('A','B')

    def test_queue_synchronizes_once_then_runs_in_order(self):
        from automation.task_policy import settings
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);state=Mock();state.lock=threading.RLock();state.rename_stop=threading.Event()
            config=settings({'enabled':['lodge','lock']})
            ctx=dict(signature={},cats=[],targets=[],selected=[])
            stage=dict(applied=True,status='complete',cats=[])
            with patch.object(runtime,'RUNS',root),patch.object(runtime,'JOURNAL',root/'journal.json'),\
                 patch.object(runtime,'configuration',return_value=config),patch.object(runtime,'context',return_value=ctx),\
                 patch.object(runtime,'signature',return_value={}),patch('automation.task_device.TaskDevice') as driver:
                driver.return_value.device.timings={}
                calls=[];driver.return_value.lock.side_effect=lambda:calls.append('lock')
                driver.return_value.lodge.side_effect=lambda:calls.append('lodge')
                run=runtime.TaskRun(state,'http://127.0.0.1:1234');run.synchronize=Mock(return_value=stage)
                run.run();run.synchronize.assert_called_once()
                self.assertEqual(calls,['lock','lodge']);self.assertEqual(run.journal['status'],'complete')

    def test_full_scan_is_selectable_and_precedes_cultivation(self):
        from automation.task_policy import settings,execution_order
        config=settings({'enabled':['lodge','talent','scan','feed','lock']})
        self.assertEqual(execution_order(config['enabled']),['scan','lock','feed','talent','lodge'])

    def test_windows_transient_file_lock_retries_without_truncation(self):
        from automation import storage
        with tempfile.TemporaryDirectory() as temporary:
            path=Path(temporary)/'state.json';path.write_text('old')
            original=storage.os.replace
            attempts=[]
            def replace(a,b):
                attempts.append(1)
                if len(attempts)==1:
                    self.assertEqual(path.read_text(),'old')
                    raise PermissionError('reader holds file')
                original(a,b)
            with patch.object(storage.os,'replace',side_effect=replace),patch.object(storage.time,'sleep'):
                storage.safe_write_json(path,{'ok':True})
            self.assertEqual(json.loads(path.read_text()),{'ok':True})
            self.assertEqual(list(path.parent.glob('*.tmp')),[])

    def test_permanent_file_lock_preserves_old_file(self):
        from automation import storage
        with tempfile.TemporaryDirectory() as temporary:
            path=Path(temporary)/'state.json';path.write_text('old')
            with patch.object(storage.os,'replace',side_effect=PermissionError('locked')),patch.object(storage.time,'sleep'):
                with self.assertRaises(PermissionError):storage.safe_write_json(path,{'new':True})
            self.assertEqual(path.read_text(),'old')
            self.assertEqual(list(path.parent.glob('*.tmp')),[])

    def test_quick_lodge_reads_level_on_demand_without_detail_files(self):
        from automation.task_device import TaskDevice
        d=TaskDevice.__new__(TaskDevice);d.run=Mock();d.run.ctx={'targets':['A']}
        d.stage={'cats':[dict(instance_id='A')]};d.cats={'A':{'nickname':'name'}};d.facts={}
        d.select=Mock(side_effect=lambda key:d.facts.update({key:{'level':20}}))
        d.nav=Mock();d.nav._enter_cattery.side_effect=RuntimeError('stop before lodge write')
        with self.assertRaisesRegex(RuntimeError,'stop before lodge write'):d.lodge()
        d.select.assert_called_once_with('A')

    def test_quick_feed_checks_only_candidates_not_all_detail_files(self):
        from automation.task_device import TaskDevice
        from automation.task_policy import settings
        d=TaskDevice.__new__(TaskDevice);d.run=Mock();d.run.directory=Path('unused');d.run.journal={}
        d.run.config=settings({});d.run.ctx=dict(targets=['A'],selected=['A'],protected=['A'],material_protected=['A','C'],signature={})
        d.cats={k:dict(id=k,cat_id='steel',nickname=k,grade='C') for k in ('A','B','C')}
        d.stage={'cats':[dict(instance_id=k,page=0,slot=i) for i,k in enumerate(d.cats)]}
        d.facts={};d.device=Mock(serial='d')
        d.select=Mock(side_effect=lambda k:d.facts.update({k:dict(level=1,locked=False)}))
        d.skill=Mock(side_effect=lambda k:d.facts.update({k:dict(level=20,skill_level=1)}))
        with patch('automation.task_device.safe_write_json'):
            preview=d.prepare_feed()
        self.assertEqual(preview['plan'][0]['materials'],['B'])
        d.select.assert_called_once_with('B');d.skill.assert_called_once_with('A')

    def test_feed_reuses_this_run_lock_observations(self):
        from automation.task_device import TaskDevice
        from automation.task_policy import settings
        d=TaskDevice.__new__(TaskDevice);d.run=Mock();d.run.directory=Path('unused');d.run.journal={}
        d.run.config=settings({});d.run.ctx=dict(targets=['A'],selected=['A'],protected=['A'],signature={})
        d.cats={k:dict(id=k,cat_id='steel',nickname=k,grade='C') for k in ('A','B','C')}
        d.stage={'cats':[dict(instance_id=k,page=0,slot=i) for i,k in enumerate(d.cats)]}
        d.facts={'B':dict(level=1,locked=False),'C':dict(level=1,locked=True)};d.device=Mock(serial='d')
        d.select=Mock();d.skill=Mock(side_effect=lambda k:d.facts.update({k:dict(level=20,skill_level=1)}))
        with patch('automation.task_device.safe_write_json'):
            preview=d.prepare_feed()
        d.select.assert_not_called()
        self.assertEqual(preview['plan'][0]['materials'],['B'])


if __name__=='__main__':unittest.main()

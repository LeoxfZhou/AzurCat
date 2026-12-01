import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock,patch
from automation import server,task_runtime,graduation_state,scan_training
from automation.task_device import TaskDevice
from automation.task_policy import settings

class ScanGraduationIntegrationTests(unittest.TestCase):
    def test_scan_only_chains_after_verified_apply_and_switch(self):
        for enabled,verified in ((True,True),(False,True),(True,False)):
            with self.subTest(enabled=enabled,verified=verified),tempfile.TemporaryDirectory() as tmp:
                root=Path(tmp);stage=dict(run_id='scan',status='complete',device_serial='test',cats=[{'current_evidence':{'verified':True}}])
                with patch.object(server,'RUNTIME',root),patch.object(server,'RUNS',root),patch.object(server,'Scanner') as scanner,patch.object(server,'automatically_verified',return_value=verified),patch.object(server,'reviewed_inventory',return_value=[]),patch.object(server,'save_inventory') as save,patch.object(server,'selected_serial',return_value='test'),patch.object(task_runtime,'configuration',return_value=settings({'scan_graduate':enabled})),patch.object(task_runtime,'TaskRun') as run,patch.object(scan_training,'prepare',return_value={'status':'ready'}) as prepare,patch.object(server,'Renamer') as renamer,patch.object(server.web_sync,'after_inventory') as sync:
                    scanner.return_value.run.return_value=stage
                    state=server.AutomationState();state.start_scan(origin='http://127.0.0.1:1234');state.worker.join(5)
                    self.assertFalse(state.worker.is_alive());self.assertEqual(save.called,verified)
                    self.assertEqual(prepare.called,verified)
                    self.assertEqual(sync.call_count,int(verified))
                    run.assert_not_called();renamer.assert_not_called()
                    scanner.assert_called_once();scanner.return_value.run.assert_called_once()

    def test_completed_route_change_stops_before_talent_actions(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(graduation_state,'PATH',Path(tmp)/'graduation.json'):
            cat=dict(id='C',cat_id='steel',initial=['x1'],grade='C')
            graduation_state.observe(cat,['x3'],['x3'],True,'screenshot')
            d=TaskDevice.__new__(TaskDevice);d.cats={'C':cat};d.run=Mock();d.run.ctx={'routes':{'C':['x3']}}
            d.current_talents=Mock();d.reset_one=Mock();d.train_one('C');d.reset_one.assert_not_called();d.current_talents.assert_not_called()
            d.run.ctx['routes']['C']=['y3']
            with self.assertRaisesRegex(task_runtime.Assistance,'目标发生变化'):d.train_one('C')
            d.reset_one.assert_not_called()
            self.assertEqual(graduation_state.previous(dict(cat,initial=['x2'])),{})

if __name__=='__main__':unittest.main()

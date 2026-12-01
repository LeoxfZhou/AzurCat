import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock,patch
from automation import server,scan_training,scan_recovery


class AppliedRecheckTests(unittest.TestCase):
    def test_applied_inventory_reuses_evidence_without_scanning_or_saving_inventory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            with patch.object(server,'RUNTIME',root),patch.object(server,'RUNS',root),patch.object(server,'selected_serial',return_value='test'),patch.object(server,'Recognizer'),patch.object(server,'Scanner') as scanner,patch.object(server,'Renamer') as rename,patch.object(server,'save_inventory') as save,patch.object(scan_recovery,'recover') as repair,patch.object(scan_training,'prepare') as prepare:
                state=server.AutomationState()
                state.stage=dict(status='complete',run_id='r',device_serial='test',applied=True,cats=[{'current_evidence':{'verified':False}}])
                def ready(stage,origin):stage['rename_plan']={'status':'ready','items':[]}
                prepare.side_effect=ready
                state.recheck(origin='http://127.0.0.1:1');state.worker.join(5)
                self.assertFalse(state.worker.is_alive());self.assertEqual(state.job['status'],'complete')
                self.assertTrue(state.stage['applied']);repair.assert_called_once();prepare.assert_called_once()
                scanner.assert_not_called();rename.assert_not_called();save.assert_not_called()
                state.stage['cats'][0]['current_evidence']['verified']=True
                repair.reset_mock()
                state.recheck(origin='http://127.0.0.1:1');state.worker.join(5)
                repair.assert_not_called();self.assertEqual(prepare.call_count,2)

if __name__=='__main__':unittest.main()

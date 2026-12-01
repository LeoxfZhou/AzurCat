import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock,patch
from automation import graduation_state
from automation.task_device import TaskDevice
from automation.task_runtime import Assistance

class GraduationTests(unittest.TestCase):
    def test_legacy_task_never_scans_or_renames(self):
        driver=TaskDevice.__new__(TaskDevice);driver.device=Mock();driver.select=Mock()
        with self.assertRaisesRegex(Assistance,'统一预览'):driver.graduate()
        driver.select.assert_not_called();driver.device.click.assert_not_called()

    def test_failed_batch_does_not_publish_partial_graduation(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(graduation_state,'PATH',Path(tmp)/'g.json'):
            a=dict(id='a',cat_id='steel',initial=['x1']);b=dict(id='b',cat_id='steel',initial=['x1'])
            graduation_state.observe(b,['x3'],['x3'],True,'before')
            before=graduation_state.PATH.read_bytes()
            with self.assertRaisesRegex(ValueError,'目标路线'):
                graduation_state.observe_batch([(a,['x3'],['x3'],True,'a'),(b,['y3'],['y3'],True,'b')])
            self.assertEqual(graduation_state.PATH.read_bytes(),before)
            with patch.object(graduation_state,'safe_write_json',wraps=graduation_state.safe_write_json) as save:
                graduation_state.observe_batch([(a,['x3'],['x3'],True,'a'),(b,['x3'],['x3'],True,'b')])
                save.assert_called_once()

if __name__=='__main__':unittest.main()

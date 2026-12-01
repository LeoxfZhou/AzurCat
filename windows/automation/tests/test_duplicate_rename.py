import unittest
from unittest.mock import Mock,patch
from automation.rename import Renamer,duplicate_identity


class DuplicateRenameTests(unittest.TestCase):
    def test_only_unique_complete_fingerprint_is_accepted(self):
        rows=[dict(instance_id=k,current_evidence=dict(verified=True,ids=ids)) for k,ids in [('a',['x']),('b',['y'])]]
        self.assertEqual(duplicate_identity(rows,'a'),{'x'})
        rows[1]['current_evidence']['ids']=['x']
        with self.assertRaisesRegex(ValueError,'相同'):duplicate_identity(rows,'a')
        rows[1]['current_evidence']['verified']=False
        with self.assertRaisesRegex(ValueError,'证据'):duplicate_identity(rows,'a')

    def test_readback_mismatch_never_opens_rename_dialog(self):
        worker=Renamer.__new__(Renamer);worker.device=Mock();worker.recognizer=Mock();worker._capture=Mock(return_value='talents')
        worker.recognizer.page.return_value='talents';worker.recognizer.talents={'x':dict(family_id='x',level=1),'y':dict(family_id='y',level=1)}
        with patch('automation.task_vision.page_talents',return_value=['y']),patch('automation.task_vision.empty_slots',return_value=4):
            with self.assertRaisesRegex(RuntimeError,'未提交'):worker._verify_duplicate_talents({'id':'a','current':'猫'},{'x'})
        worker.device.click.assert_called_once_with(53,350)

    def test_exact_match_returns_to_same_detail(self):
        worker=Renamer.__new__(Renamer);worker.device=Mock();worker.recognizer=Mock();worker._capture=Mock(side_effect=['top','bottom','detail'])
        worker.recognizer.page.side_effect=['talents','talents','talents','cattery']
        worker.recognizer.ocr.nickname.return_value={'consistent':True,'value':'猫'}
        worker.recognizer.talents={'x':dict(family_id='x',level=1)}
        with patch('automation.task_vision.page_talents',return_value=['x']),patch('automation.task_vision.empty_slots',return_value=4):
            worker._verify_duplicate_talents({'id':'a','current':'猫'},{'x'})
        self.assertEqual([c.args for c in worker.device.click.call_args_list],[(53,350),(42,30)])

if __name__=='__main__':unittest.main()

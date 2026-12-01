import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock,patch
import cv2
import numpy as np
from automation import initial_evidence as evidence
from automation.verification import audit_stage,record_digest,VERSION


class InitialEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);cv2.imwrite(str(self.root/'preview.png'),np.zeros((720,1280,3),dtype=np.uint8))
        self.row={'cat_id':{'value':'steel'},'nickname':{'value':'cat-name'}}
        self.local={'cat_id':'steel','nickname':'cat-name','instance_id':'CAT0008','initial_talent_ids':'a + b'}
        self.action={'id':'action','kind':'reset','status':'verified','device':'device','cat':'CAT0008',
                     'details':{'preview_evidence':'preview.png','evidence':'confirm.png'}}
        self.recognizer=Mock();self.recognizer.ocr.nickname.return_value={'consistent':True,'value':'cat-name'}
        self.recognizer.ocr.consensus.return_value={'consistent':True,'value':'天赋重置'}
        self.talents={'consistent':True,'icons_consistent':True,'ids':['a','b']}
        for p in (patch.object(evidence,'RUNS',self.root),patch.object(evidence,'read_csv',return_value=[self.local]),
                  patch.object(evidence.task_actions,'read',return_value=[self.action]),
                  patch('automation.verification.exact_talents',return_value=self.talents)):
            p.start();self.addCleanup(p.stop)

    def test_verified_same_instance_screenshot_with_hash(self):
        target=self.root/'copy.png';evidence.recover(self.recognizer,self.row,'device',target)
        self.assertTrue(evidence.valid_archive(self.row,target))
        target.write_bytes(b'changed')
        self.assertFalse(evidence.valid_archive(self.row,target))

    def test_unknown_reset_or_device_cannot_supply_initials(self):
        for change in ({'status':'submitted'},{'device':'other'},{'cat':'CAT9999'}):
            original=self.action.copy();self.action.update(change)
            with self.assertRaises(ValueError):evidence.recover(self.recognizer,self.row,'device',self.root/'copy.png')
            self.action.update(original)

    def test_mismatch_and_ambiguous_identity_block(self):
        self.talents['ids']=['a','wrong']
        with self.assertRaisesRegex(ValueError,'交叉确认'):evidence.recover(self.recognizer,self.row,'device',self.root/'copy.png')
        with patch.object(evidence,'read_csv',return_value=[self.local,self.local]):
            with self.assertRaisesRegex(ValueError,'唯一'):evidence.recover(self.recognizer,self.row,'device',self.root/'copy.png')

    def test_duplicate_discovered_later_in_scan_blocks_archive(self):
        row=dict(self.row,initial_talents=[{'value':'a'},{'value':'b'}],page=0,slot=0,
                 archived_initial={'action_id':'a'},scan_key='scan-1')
        row['verification']={'version':VERSION,'status':'passed','issues':[],'digest':record_digest(row)}
        other=dict(self.row,initial_talents=row['initial_talents'],page=1,slot=0,scan_key='scan-2')
        other['verification']={'version':VERSION,'status':'passed','issues':[],'digest':record_digest(other)}
        stage={'cats':[row,other],'pages':[],'expected_count':2}
        audit_stage(self.recognizer,stage,self.root,reaudit=False)
        self.assertEqual(row['verification']['status'],'blocked')
        self.assertIn('不唯一',row['needs_review'])

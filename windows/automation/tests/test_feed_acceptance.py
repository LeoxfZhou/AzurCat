import copy,json,tempfile,threading,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch
import cv2
from automation.recognition import ROOT
from automation.task_device import TaskDevice
from automation import task_actions,storage
from automation.task_vision import feed_state
from automation.recognition import Recognizer


class FeedCommitTests(unittest.TestCase):
 def test_one_material_removed_only_after_readback_preserves_original_fields(self):
  from automation import task_device as m
  for interrupted_at in (None,'before_csv','after_csv','after_stage'):
   with self.subTest(interrupted_at=interrupted_at), tempfile.TemporaryDirectory() as temp:
    self.check_local_commit(interrupted_at,Path(temp))

 def check_local_commit(self,interrupted_at,root):
  from automation import task_device as m
  inventory=root/'inventory.csv'
  with patch.object(storage,'INVENTORY',inventory),patch.object(m,'INVENTORY',inventory),patch.object(m,'RUNS',root),patch.object(task_actions,'PATH',root/'actions.json'),patch('automation.task_runtime.signature',return_value={'new':'signature'}):
    rows=[dict(instance_id=k,cat_id='justice',nickname=k,initial_talent_ids='x + y') for k in ('target','material','keep')]
    storage.save_inventory(rows)
    evidence=root/'test-run'/'target-material-feed-count.png'
    evidence.parent.mkdir();evidence.write_bytes(b'verified count screenshot')

    def driver_for(actual_rows, stage):
     d=TaskDevice.__new__(TaskDevice);d.device=Mock(serial='test');d.run=Mock(run_id='test-run')
     d.run.ctx={'signature':{},'cats':[dict(id=r['instance_id']) for r in actual_rows]}
     d.run.preview={'signature':{}}
     d.cats={r['instance_id']:r for r in actual_rows};d.facts={}
     d.stage=stage;d.publish_stage=Mock();d.nav=Mock()
     return d

    original=dict(run_id='scan',cats=[dict(instance_id=r['instance_id']) for r in rows])
    d=driver_for(rows,copy.deepcopy(original))
    action=task_actions.submit('test','target','feed',{'material':'material'})
    if interrupted_at is None:
     d.finish_feed('target','material',action,dict(level=27,skill=2))
    else:
     error=OSError('interrupted write')
     if interrupted_at=='before_csv':
      interruption=patch.object(m,'save_inventory',side_effect=error)
     elif interrupted_at=='after_csv':
      interruption=patch.object(d,'publish_stage',side_effect=error)
     else:
      interruption=patch.object(task_actions,'verified',side_effect=error)
     with interruption,self.assertRaisesRegex(OSError,'interrupted write'):
      d.finish_feed('target','material',action,dict(level=27,skill=2))
     loaded_stage=d.stage if interrupted_at=='after_stage' else original
     d=driver_for(m.read_csv(inventory),loaded_stage)
     d.finish_verified_feed(task_actions.unresolved('test')[0])
    self.assertEqual(m.read_csv(inventory),[rows[0],rows[2]])
    self.assertEqual(task_actions.read()[0]['status'],'verified')
    self.assertTrue(d.stage['positions_stale']);self.assertEqual(d.stage['expected_count'],2)
    self.assertEqual(len(list(root.glob('inventory.csv.backup-*'))),1)
    self.assertEqual(d.device.method_calls,[])

if __name__=='__main__':unittest.main()


class FeedFixedGrowthTests(unittest.TestCase):
 def test_level30_unlock_refresh_preserves_initial_evidence(self):
  from automation import task_device as m
  from automation.verification import record_digest,VERSION,automatically_verified
  import numpy as np
  with tempfile.TemporaryDirectory() as temp,patch.object(m,'RUNS',Path(temp)):
   d=TaskDevice.__new__(TaskDevice);d.run=Mock();d.cats={'target':dict(fixed=True,cat_id='drake',nickname='固定猫')}
   r=dict(instance_id='target',cat_id={'value':'drake'},nickname={'value':'固定猫'},page=0,slot=0,
      detail_image='original-level1.png',initial_talents=[{'value':'fixed_battle_readiness'},{'value':'helm_small_1'}],
      current_evidence=dict(verified=True,level=1,ids=['fixed_battle_readiness','helm_small_1']))
   r['verification']=dict(version=VERSION,status='passed',issues=[],digest=record_digest(r))
   original=copy.deepcopy(r);d.stage=dict(run_id='scan',cats=[r]);d.publish_stage=Mock();d.screen=Mock(return_value=np.zeros((720,1280,3),dtype=np.uint8))
   d.recognizer=Mock();d.recognizer.page.return_value='cattery'
   d.recognizer.ocr.nickname.return_value=dict(consistent=True,value='固定猫')
   d.recognizer.ocr.level.return_value=dict(consistent=True,value='LV.30')
   with patch('automation.portrait.candidates',return_value=[dict(value='drake',inliers=40),dict(value='other',inliers=5)]):
    d.refresh_feed_growth('target',dict(level=30))
   self.assertTrue(automatically_verified(r));self.assertTrue(r['current_evidence']['verified'])
   self.assertEqual(r['current_evidence']['level'],30)
   self.assertIn('special_fate',r['current_evidence']['ids'])
   self.assertEqual(r['initial_talents'],original['initial_talents']);self.assertEqual(r['detail_image'],original['detail_image'])
   d.recognizer.ocr.nickname.return_value=dict(consistent=True,value='另一只')
   with patch('automation.portrait.candidates',return_value=[]),self.assertRaises(Exception):d.refresh_feed_growth('target',dict(level=30))
   self.assertFalse(r['current_evidence']['verified']);self.assertEqual(r['current_evidence']['images'],{})

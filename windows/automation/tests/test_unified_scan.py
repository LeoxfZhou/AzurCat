import copy
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock,patch
from automation import scan_training as s, task_runtime, graduation_state, server


class UnifiedScanTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        for obj,key,value in [(s,'RUNS',self.root),(graduation_state,'PATH',self.root/'graduation.json')]:
            p=patch.object(obj,key,value);p.start();self.addCleanup(p.stop)
        (self.root/'r').mkdir();(self.root/'r'/'current.png').write_bytes(b'evidence')
        evidence=dict(ids=['x3'],verified=True,images={'current.png':hashlib.sha256(b'evidence').hexdigest()})
        self.stage=dict(run_id='r',cats=[dict(instance_id='C',cat_id={'value':'steel'},initial_talents=[{'value':'x1'}],current_evidence=evidence)])
        self.ctx=dict(cats=[dict(id='C',cat_id='steel',initial=['x1'],nickname='旧名',suggested_name='潜雷丙1',grade='C')],routes={'C':['x3']},signature={'tasks.json':'a'})
        self.talents={f'x{i}':dict(level=i,family_id='x') for i in (1,2,3)}
        self.config={'scan_graduate':True}

    def build(self):return s.build(self.stage,self.ctx,self.config,self.talents)

    def test_c_grade_graduation_combines_base_and_suffix_once(self):
        plan=self.build();self.assertEqual(plan['items'][0]['target'],'潜雷丙1成')
        self.assertTrue(plan['items'][0]['graduated']);self.assertTrue(plan['items'][0]['strict_target'])
        self.ctx['cats'][0]['suggested_name']='潜雷丙1成'
        self.assertEqual(self.build()['items'][0]['target'],'潜雷丙1成')

    def test_growing_and_disabled_suffix(self):
        self.stage['cats'][0]['current_evidence']['ids']=['x2']
        self.assertEqual(self.build()['items'][0]['target'],'潜雷丙1')
        self.stage['cats'][0]['current_evidence']['ids']=['x3'];self.config['scan_graduate']=False
        self.assertTrue(self.build()['items'][0]['graduated']);self.assertEqual(self.build()['items'][0]['target'],'潜雷丙1')

    def test_missing_or_incomplete_evidence_blocks_entire_plan(self):
        for evidence in ({},dict(verified=False,error='五槽不完整')):
            self.stage['cats'][0]['current_evidence']=evidence
            with self.assertRaises(ValueError):self.build()

    def test_modified_image_and_overlong_name_block(self):
        (self.root/'r'/'current.png').write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError,'截图'):self.build()
        (self.root/'r'/'current.png').write_bytes(b'evidence')
        self.ctx['cats'][0]['suggested_name']='一二三四五六七八'
        with self.assertRaisesRegex(ValueError,'过长'):self.build()

    def test_preview_validation_tamper_stale_and_completed_rename(self):
        plan=self.build();self.stage['rename_plan']=plan
        rows=[dict(instance_id='C',cat_id='steel',nickname='旧名',initial_talent_ids='x1')]
        with patch.object(s,'read_csv',return_value=rows),patch.object(task_runtime,'signature',return_value={'tasks.json':'a'}) as sig:
            self.assertEqual(s.validate(self.stage,plan['items'],'batch'),plan['items'])
            with self.assertRaises(ValueError):s.validate(self.stage,[dict(plan['items'][0],target='伪造')],'batch')
            with self.assertRaises(ValueError):s.validate(self.stage,[],'batch')
            sig.return_value={'tasks.json':'b'}
            with self.assertRaisesRegex(ValueError,'失效'):s.validate(self.stage,plan['items'],'batch')
            sig.return_value={'tasks.json':'a'};rows[0]['nickname']='潜雷丙1成'
            self.assertEqual(s.validate(self.stage,[],'batch'),[])

    def test_fixed_growth_uses_actual_level_not_locked_final(self):
        scanner=Mock();scanner.run_dir=self.root/'r'
        scanner.recognizer.ocr.level.return_value={'value':'LV.5','consistent':True}
        row=dict(cat_id={'value':'fixed'},detail_image='current.png')
        with patch.object(s,'read_csv',return_value=[dict(cat_id='fixed',level='0',talent_ids='x1'),dict(cat_id='fixed',level='5',talent_ids='x2'),dict(cat_id='fixed',level='30',talent_ids='x3')]):
            s.capture_fixed(scanner,row,None,None)
        self.assertEqual(row['current_evidence']['ids'],['x2'])
        self.assertTrue(row['current_evidence']['verified'])
        scanner.device.click.assert_not_called()

    def test_fixed_repair_uses_detail_level_and_never_requires_talent_page(self):
        row=self.stage['cats'][0]
        row['detail_image']='current.png'
        row['current_evidence'].update(verified=False,source='fixed_growth_at_verified_level')
        row['verification']={}
        rec=Mock();rec.page.return_value='cattery'
        rec.ocr.level.return_value={'value':'LV.29','consistent':True}
        routes=[dict(cat_id='steel',level='0',talent_ids='x1'),dict(cat_id='steel',level='30',talent_ids='x3')]
        with patch('automation.verification.automatically_verified',return_value=True),patch('automation.verification.record_digest',return_value='digest'),patch.object(s,'read_csv',return_value=routes),patch.object(s.cv2,'imread',return_value=object()),patch.object(s,'page_talents') as ordinary:
            self.assertEqual(s.repair_evidence(self.stage,rec),1)
        ordinary.assert_not_called()
        self.assertEqual(row['current_evidence']['ids'],['x1'])
        self.assertTrue(row['current_evidence']['verified'])

    def test_current_capture_only_scrolls_same_page(self):
        scanner=Mock();scanner.run_dir=self.root/'r';scanner.recognizer.page.return_value='talents'
        scanner.recognizer.talents=self.talents
        scanner.recognizer.ocr.read.return_value=[{'text':'未习得','box':[770,y,55,16]} for y in (190,292,394,496)]
        scanner.recognizer.ocr.consensus.return_value={'value':'未习得','consistent':True}
        def capture(name):
            (scanner.run_dir/name).write_bytes(b'image');return name
        scanner._capture.side_effect=capture;row={'slot':0}
        with patch.object(s,'page_talents',return_value=['x1']):frames=s.capture_current(scanner,row,0)
        self.assertTrue(row['current_evidence']['verified']);self.assertEqual(len(row['current_evidence']['images']),2)
        scanner.device.click.assert_not_called()
        self.assertEqual(len(frames),2)
        scanner.device.swipe.assert_called_once_with(1010,515,1010,205,650)
        scanner.recognizer.ocr.read.return_value=[]
        with patch.object(s,'page_talents',return_value=['x1']):s.capture_current(scanner,row,0)
        self.assertFalse(row['current_evidence']['verified'])

    def test_auto_graduation_job_cannot_be_started(self):
        with self.assertRaisesRegex(ValueError,'不允许自动'):task_runtime.TaskRun(Mock(),'http://127.0.0.1:1',after_scan=True)

    def test_ignored_first_swipe_retries_without_leaving_cat(self):
        scanner=Mock();scanner.run_dir=self.root/'r';scanner.recognizer.page.return_value='talents'
        scanner.recognizer.talents=self.talents
        def capture(name):
            (scanner.run_dir/name).write_bytes(b'image');return name
        scanner._capture.side_effect=capture
        row={'slot':0}
        with patch.object(s,'page_talents',return_value=['x1']),patch.object(s,'empty_slots',side_effect=[3,3,4]):
            frames=s.capture_current(scanner,row,0)
        self.assertTrue(row['current_evidence']['verified'])
        self.assertEqual(len(row['current_evidence']['images']),3)
        self.assertEqual(scanner.device.swipe.call_count,2)
        self.assertIn('retry1',frames[-1]);scanner.device.click.assert_not_called()

    def test_batch_requires_valid_evidence_without_extra_confirmation(self):
        with patch.object(server,'RUNTIME',self.root),patch.object(server,'selected_serial',return_value='test'),patch.object(server,'Renamer') as rename:
            state=server.AutomationState();state.stage=dict(applied=True,device_serial='test')
            with self.assertRaisesRegex(ValueError,'扫描'):state.start_rename({'plans':[{'id':'C'}],'mode':'batch'})
            rename.assert_not_called()

if __name__=='__main__':unittest.main()

import copy
import csv
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

GAME=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(GAME/'tools'))
import fleet_plans as f
import fleet_catalog
import windows_sync as w
import local_transaction as tx


class SyncTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.catalog=self.root/'data/azur_lane/fleet_ships'
        self.catalog.mkdir(parents=True)
        shutil.copy2(GAME/'data/azur_lane/fleet_ships/catalog.json',self.catalog/'catalog.json')
        shutil.copytree(GAME/'data/azur_lane/commander_cats',self.catalog.parent/'commander_cats')
        self.user=self.root/'user/azur_lane/fleet_plans.json';self.user.parent.mkdir(parents=True)
        self.inventory=self.user.with_name('commander_cat_inventory.csv')
        self.inventory.write_text('instance_id,cat_id,nickname,initial_talent_ids\nCAT0002,steel,原昵称,command_submarine_1 + helm_small_1 + special_fire\n',encoding='utf8')
        self.session=self.root/'session';self.session.mkdir()
        self.doc=dict(version=1,plans=[dict(id='p',name='主线',mode='campaign',teams=[])])
        self.transfer=dict(format='game-assistant-fleet-transfer',formatVersion=1,ruleVersion=f.RULE_VERSION,
            fleetRuleVersion=f.FLEET_RULE_VERSION,document=self.doc,recommendations={},ships=[],
            catalogSha256=f.revision(self.catalog/'catalog.json'))

    def run_action(self,action,request={}):return w.run(action,request,self.catalog,self.user,self.session)

    def test_export_passes_unmodified_mac_protocol_validator(self):
        result=self.run_action('inventory-export',dict(directory=str(self.root/'导出')))
        output=self.root/'validated'
        subprocess.run([sys.executable,'-X','utf8',str(GAME/'tools/prepare_commander_cat_import.py'),
            '--output',str(output),result['zip']],check=True,capture_output=True)
        self.assertEqual((output/'commander_cat_inventory.csv').read_bytes(),self.inventory.read_bytes())

    def test_export_selections(self):
        self.user.write_text(json.dumps(self.doc),encoding='utf8')
        before=(self.inventory.read_bytes(),self.user.read_bytes())
        destination=self.root/'selected'
        with self.assertRaisesRegex(ValueError,'至少选择'):
            self.run_action('inventory-export',dict(directory=str(destination),includeInventory=False,includeFleets=False))
        self.assertFalse(destination.exists())
        for cats, plans in ((True,False),(False,True),(True,True)):
            result=self.run_action('inventory-export',dict(directory=str(destination),includeInventory=cats,includeFleets=plans))
            folder=Path(result['directory'])
            expected={'commander_cat_inventory.csv','commander_cat_manifest.json','commander_cat_inventory.zip'} if cats else set()
            if plans: expected.add('mac-fleet-plans.json')
            self.assertEqual(set(result['files']),expected)
            self.assertEqual({p.name for p in folder.iterdir()},expected)
            if plans:
                value=json.loads((folder/'mac-fleet-plans.json').read_text(encoding='utf8'))
                document,_=w.validate_transfer(value,self.catalog,f.inventory_facts(self.inventory))
                self.assertEqual(document,self.doc)
            if cats:
                import zipfile
                with zipfile.ZipFile(result['zip']) as archive:
                    self.assertEqual(set(archive.namelist()),{'commander_cat_inventory.csv','commander_cat_manifest.json'})
        self.assertEqual(before,(self.inventory.read_bytes(),self.user.read_bytes()))

    def test_import_repeat_and_restart_preserve_inventory(self):
        before=self.inventory.read_bytes()
        for _ in range(2):
            preview=self.run_action('import-preview',dict(transfer=self.transfer))
            self.run_action('import-apply',dict(previewId=preview['previewId']))
        self.assertEqual(json.loads(self.user.read_text())['plans'],self.doc['plans'])
        self.assertEqual(self.inventory.read_bytes(),before)
        self.assertEqual(len(f.load(self.user,f.read_catalog(self.catalog))[0]['plans']),1)

    def test_versions_and_unknown_ships_rejected(self):
        bad=copy.deepcopy(self.transfer);bad['formatVersion']=2
        with self.assertRaisesRegex(ValueError,'版本'):self.run_action('import-preview',dict(transfer=bad))
        bad=copy.deepcopy(self.transfer)
        bad['document']['plans'][0]['teams']=[dict(id='t',name='队',kind='surface',goal='damage',priority=1,slots=['bad','','','','',''])]
        with self.assertRaises(ValueError):self.run_action('import-preview',dict(transfer=bad))
        self.assertFalse(self.user.exists())

    def test_changed_data_invalidates_confirmation(self):
        preview=self.run_action('import-preview',dict(transfer=self.transfer))
        self.inventory.write_text(self.inventory.read_text(encoding='utf8').replace('原昵称','新昵称'),encoding='utf8')
        with self.assertRaisesRegex(ValueError,'数据已变化'):self.run_action('import-apply',dict(previewId=preview['previewId']))

    def populated_transfer(self):
        value=copy.deepcopy(self.transfer)
        plan=value['document']['plans'][0]
        plan['teams']=[dict(id='t',name='队',kind='surface',goal='damage',priority=1,slots=['']*6)]
        facts=f.inventory_facts(self.inventory)
        facts['CAT9999']=dict(catId='oscar',initial=['special_fire'])
        def member(key):
            return dict(id=key,catId=facts[key]['catId'],name='猫',nickname='旧昵称',grade='B',target='火',
                        retained='火',acquire='无',upgrades='无',replacement='无',flexible='无',points=0,
                        reasons=[],talentValue=4,skillValue=0,targetTalentIds=['special_fire'])
        value['recommendations']={'p':dict(ruleVersion=f.FLEET_RULE_VERSION,planFingerprint=f.fingerprint(plan),
            calculatedAt='2026-10-06T00:00:00Z',usedCats=facts,
            result=dict(teams=[dict(id='t',name='队',complete=True,commander=member('CAT0002'),staff=member('CAT9999'))]))}
        return value

    def test_missing_cat_is_stale_and_unknown_talent_rejected(self):
        value=self.populated_transfer()
        self.assertEqual(self.run_action('import-preview',dict(transfer=value))['stale'],['p'])
        value['recommendations']['p']['result']['teams'][0]['staff']['targetTalentIds']=['unknown']
        with self.assertRaisesRegex(ValueError,'未知目标天赋'):self.run_action('import-preview',dict(transfer=value))

    def test_stale_saved_team_survives_document_edit(self):
        value=self.populated_transfer();value['document']['plans'][0]['teams']=[]
        self.assertEqual(self.run_action('import-preview',dict(transfer=value))['stale'],['p'])

    def test_catalog_hash_difference_is_explicit_and_field_conflict_rejected(self):
        value=copy.deepcopy(self.transfer);value['catalogSha256']='0'*64
        self.assertIn('整体校验值不同',self.run_action('import-preview',dict(transfer=value))['catalogWarning'])
        ship=next(s for s in f.read_catalog(self.catalog)['ships'] if s['groups']==['后排'])
        value['document']['plans'][0]['teams']=[dict(id='t',name='队',kind='surface',goal='damage',priority=1,slots=[ship['id']]+['']*5)]
        value['ships']=[dict(ship,faction='错误阵营')]
        with self.assertRaisesRegex(ValueError,'差异 ID'):self.run_action('import-preview',dict(transfer=value))

    def test_pair_transaction_rolls_back_and_recovers(self):
        a=self.root/'a';b=self.root/'b';a.write_bytes(b'old-a');b.write_bytes(b'old-b')
        actual=tx.atomic_bytes;failed=False
        def inject(path,data):
            nonlocal failed
            if Path(path)==b and data==b'new-b' and not failed:
                failed=True;raise OSError('injected')
            actual(path,data)
        with patch.object(tx,'atomic_bytes',side_effect=inject),self.assertRaises(OSError):
            tx.commit(self.root,{a:b'new-a',b:b'new-b'})
        self.assertEqual(a.read_bytes(),b'old-a');self.assertEqual(b.read_bytes(),b'old-b')
        backup=self.root/'saved';backup.write_bytes(b'old-a');a.write_bytes(b'new-a')
        (self.root/'sync-transaction.json').write_text(json.dumps(dict(status='pending',files=[dict(target=str(a),backup=str(backup),existed=True)])))
        tx.recover(self.root);self.assertEqual(a.read_bytes(),b'old-a')

    def test_wiki_failure_keeps_active_catalog(self):
        before=(self.catalog/'catalog.json').read_bytes()
        with patch.object(fleet_catalog,'build',side_effect=ValueError('network failed')):
            w.catalog_worker(self.catalog,self.user,self.session)
        status=self.run_action('catalog-status')
        self.assertEqual(status['status'],'failed');self.assertEqual((self.catalog/'catalog.json').read_bytes(),before)

    def test_wiki_pagination_and_unknown_hull(self):
        with patch.object(fleet_catalog,'query',side_effect=[{'query':{'results':{'a':1}},'query-continue-offset':200},{'query':{'results':{'b':2}}}]):
            self.assertEqual(fleet_catalog.ask('x',[]),{'a':1,'b':2})
        self.assertEqual(fleet_catalog.groups('新舰种'),[])
        with patch.object(fleet_catalog,'query',return_value={'query':{'results':{'a':1}},'query-continue-offset':0}),self.assertRaises(ValueError):fleet_catalog.ask('x',[])

    def test_reference_change_marks_stale_only_for_used_ships(self):
        catalog=f.read_catalog(self.catalog);ship=next(s for s in catalog['ships'] if s['groups']==['后排'])
        self.doc['plans'][0]['teams']=[dict(id='t',name='队',kind='surface',goal='damage',priority=1,slots=[ship['id'],'','','','',''])]
        self.user.write_text(json.dumps(self.doc),encoding='utf8')
        saved={'p':dict(planFingerprint=f.fingerprint(self.doc['plans'][0]),usedCats={},result={'teams':[]})}
        self.user.with_name('fleet_recommendations.json').write_text(json.dumps(saved),encoding='utf8')
        stage=self.session/'wiki-test';stage.mkdir();(stage/'portraits').mkdir()
        ship['faction']='测试阵营';(stage/'catalog.json').write_text(json.dumps(catalog),encoding='utf8')
        (self.session/'catalog-status.json').write_text(json.dumps(dict(status='ready',stage=str(stage),baseline=w.baseline(self.user,self.catalog))))
        self.run_action('catalog-apply')
        saved=json.loads(self.user.with_name('fleet_recommendations.json').read_text(encoding='utf8'))
        self.assertTrue(f.recommendation_status(self.doc,saved,{})['p']['stale'])


if __name__=='__main__':unittest.main()

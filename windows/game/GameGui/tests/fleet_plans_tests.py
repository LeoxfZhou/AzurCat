import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[2]
spec=importlib.util.spec_from_file_location('fleets',ROOT/'tools/fleet_plans.py')
f=importlib.util.module_from_spec(spec);spec.loader.exec_module(f)

class FleetStorageTests(unittest.TestCase):
    def setUp(self):
        self.catalog={'ships':[dict(id='bb',baseId='bb',groups=['后排'],displayName='战列'),
            dict(id='bb改',baseId='bb',groups=['后排'],displayName='战列改'),
            dict(id='cl',baseId='cl',groups=['前排'],displayName='轻巡')]}
        self.document={'version':1,'plans':[dict(id='opsi',name='大世界',mode='opsi',teams=[
            dict(id='1',name='速刷',kind='surface',goal='speed',slots=['bb','','','cl','',''],priority=1)])]}
    def test_recommendation_staleness_only_used_cats(self):
        facts={'used':dict(catId='a',initial=['fire'])}
        saved={'opsi':dict(ruleVersion=f.FLEET_RULE_VERSION,documentFingerprint=f.fingerprint(self.document),planFingerprint=f.fingerprint(self.document['plans'][0]),usedCats=facts,result={'teams':[]})}
        self.assertFalse(f.recommendation_status(self.document,saved,dict(facts,other={} ))['opsi']['stale'])
        self.assertTrue(f.recommendation_status(self.document,saved,{})['opsi']['stale'])
        self.document['plans'][0]['teams'][0]['priority']=2
        self.assertTrue(f.recommendation_status(self.document,saved,facts)['opsi']['stale'])

    def test_old_skill_template_results_are_stale(self):
        saved={'opsi':dict(ruleVersion='fleets-2026-10-06-v4-shared-routes',
            documentFingerprint=f.fingerprint(self.document),
            planFingerprint=f.fingerprint(self.document['plans'][0]),usedCats={},result={'teams':[]})}
        self.assertTrue(f.recommendation_status(self.document,saved,{})['opsi']['stale'])
    def test_atomic_roundtrip_conflict_corruption(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'fleet_plans.json'
            self.assertEqual(f.load(path,self.catalog),({'version':1,'plans':[]},''))
            f.save(path,self.document,self.catalog,'new')
            original=path.read_bytes()
            self.assertEqual(f.load(path,self.catalog)[0],self.document)
            with self.assertRaises(ValueError): f.save(path,self.document,self.catalog,'new')
            self.assertEqual(path.read_bytes(),original)
            path.write_text('{broken')
            self.assertTrue(f.load(path,self.catalog)[1])
            with self.assertRaises(ValueError): f.save(path,self.document,self.catalog,f.revision(path))
            self.assertEqual(path.read_text(),'{broken')
    def test_slots_and_plan_isolation(self):
        second=json.loads(json.dumps(self.document['plans'][0]));second['id']='campaign';second['mode']='campaign'
        self.document['plans'].append(second)
        self.assertEqual(len(f.validate(self.document,self.catalog)['plans']),2)
        self.document['plans'][0]['teams'][0]['slots'][1]='bb改'
        with self.assertRaisesRegex(ValueError,'重复'): f.validate(self.document,self.catalog)
        self.document['plans'][0]['teams'][0]['slots']=['cl','','','bb','','']
        with self.assertRaisesRegex(ValueError,'不能放'): f.validate(self.document,self.catalog)
    def test_downloaded_catalog(self):
        catalog=f.read_catalog(ROOT/'data/azur_lane/fleet_ships')
        self.assertGreater(len(catalog['ships']),800)
        self.assertFalse(catalog['warnings'])
        u=next(s for s in catalog['ships'] if s['name']=='U-47')
        self.assertEqual(u['displayName'],'U-47（优希娜）')
        portrait_ids = {source['id'] for source in catalog['portraits']}
        for ship in catalog['ships']:
            self.assertTrue(ship['groups'])
            self.assertTrue(ship['faction'])
            self.assertIn(ship['baseId'], portrait_ids)
        import hashlib
        for source in catalog['portraits']:
            image=ROOT/'data/azur_lane/fleet_ships/portraits'/(source['id']+'.jpg')
            self.assertRegex(source['sha256'], r'^[0-9a-f]{64}$')
            if image.is_file():
                self.assertEqual(hashlib.sha256(image.read_bytes()).hexdigest(),source['sha256'])

if __name__=='__main__':unittest.main()

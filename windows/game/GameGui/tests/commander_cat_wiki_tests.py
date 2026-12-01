import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

TOOLS=Path(__file__).resolve().parents[2]/'tools'
sys.path.insert(0,str(TOOLS))
import commander_cat_wiki_catalog as catalog
import refresh_commander_cat_wiki_assets as updater
import local_transaction


class WikiTests(unittest.TestCase):
    def test_actual_two_new_growth_tables(self):
        source=updater.DATA/'wiki_sources.json'
        if not source.exists():source=updater.STAGING/'wiki_sources.json'
        text=json.loads(source.read_text(encoding='utf-8'))['page']['wikitext']['*']
        with (updater.DATA/'commander_cat_talents.csv').open(encoding='utf-8-sig',newline='') as f:
            names={r['name']:r['talent_id'] for r in csv.DictReader(f)}
        names.update({name:row[0] for name,row in catalog.NEW_TALENTS.items()})
        for name in catalog.NEW_SPECIES:
            rows=catalog.fixed_routes(text,name,names)
            self.assertEqual(len(rows),7)
            self.assertEqual(len(rows[0]['talent_ids'].split(' + ')),2)
            self.assertEqual(len(rows[-1]['talent_ids'].split(' + ')),5)
            with self.assertRaises(ValueError):catalog.fixed_routes(text.replace('Lv.25','Lv.24'),name,names)

    def test_incomplete_duplicate_and_unknown_data_fail(self):
        cats=[dict(cat_id='olaf',name='奥拉夫喵',rarity='SR')]
        talents=[dict(talent_id='t')]
        with self.assertRaises(ValueError):catalog.validate(cats*2,talents,[])
        with self.assertRaises(ValueError):catalog.validate(cats,talents,[dict(cat_id='olaf',level='0',talent_ids='unknown')])
        with self.assertRaises(ValueError):catalog.validate([],talents,[])

    def test_old_or_error_preview_cannot_apply(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'preview.json'
            for value in [dict(ok=True,applied=True),dict(ok=False,error='network')]:
                path.write_text(json.dumps(value),encoding='utf-8')
                with patch.object(updater,'PREVIEW',path),patch.object(updater,'commit') as commit:
                    with self.assertRaises(RuntimeError):updater.apply()
                    commit.assert_not_called()

    def test_publish_failure_restores_every_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);a=root/'a';b=root/'b';a.write_bytes(b'old-a');b.write_bytes(b'old-b')
            original=local_transaction.atomic_bytes
            failed=False
            def write(path,data):
                nonlocal failed
                if path==b and data==b'new-b' and not failed:
                    failed=True;raise OSError('injected disk error')
                original(path,data)
            with patch.object(local_transaction,'atomic_bytes',side_effect=write):
                with self.assertRaises(OSError):local_transaction.commit(root,{a:b'new-a',b:b'new-b'})
            self.assertEqual(a.read_bytes(),b'old-a');self.assertEqual(b.read_bytes(),b'old-b')

    def test_network_error_does_not_replace_current_assets(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);assets=root/'assets';assets.mkdir();old=assets/'old.png';old.write_bytes(b'old')
            with patch.object(updater,'STAGING',root/'pending'),patch.object(updater,'ASSETS',assets),patch.object(updater,'api',side_effect=OSError('offline')):
                with self.assertRaises(OSError):updater.prepare()
            self.assertEqual(old.read_bytes(),b'old')


if __name__=='__main__':unittest.main()

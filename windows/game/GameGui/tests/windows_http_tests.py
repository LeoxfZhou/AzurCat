"""Exercise Windows HTTP integration against a temporary personal data copy."""
import hashlib
import json
import os
from pathlib import Path
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.request

GAME=Path(__file__).resolve().parents[2]
ROOT=GAME.parent


def main():
    with tempfile.TemporaryDirectory(prefix='AzurCat-http-') as folder:
        base=Path(folder);user=base/'user';(user/'azur_lane').mkdir(parents=True)
        (user/'azur_lane/commander_cat_inventory.csv').write_text(
            'instance_id,cat_id,nickname,initial_talent_ids\n'
            'CAT0001,steel,测试甲,command_submarine_1 + helm_small_1 + special_fire\n'
            'CAT0002,oscar,测试乙,command_battleship_2 + command_cruiser_1 + gunnery_main_1\n',
            encoding='utf8')
        before={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in (user/'azur_lane').iterdir()}
        env=dict(os.environ,GAME_GUI_NO_BROWSER='1',GAME_GUI_USER_DATA_DIR=str(user),GAME_CACHE_DIR=str(base/'cache'),PYTHONUTF8='1')
        def launch():
            process=subprocess.Popen([str(ROOT/'build-windows/azur_cat.exe')],env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                text=True,encoding='utf8',creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
            output=queue.Queue()
            threading.Thread(target=lambda:output.put(process.stdout.readline()),daemon=True).start()
            try: line=output.get(timeout=20);url=re.search(r'http://127.0.0.1:\d+',line).group()
            except Exception:process.kill();raise
            return process,url
        process,url=launch()
        try:
            def get(path):
                with urllib.request.urlopen(url+path,timeout=45) as response:return json.load(response)
            token=get('/api/app/snapshot')['token']
            def post(path,value):
                from urllib.parse import urlencode
                req=urllib.request.Request(url+path,data=urlencode({'payload':json.dumps(value,ensure_ascii=False)}).encode(),headers={'X-Azur-Token':token})
                with urllib.request.urlopen(req,timeout=90) as response:return json.load(response)
            snapshot=get('/api/commander-cats/snapshot')
            assert all(c['ruleVersion']=='embryo-2026-10-06-v2' for c in snapshot['inventory'])
            fleets=get('/api/commander-cats/fleets');assert not fleets['document']['plans']
            back=[s for s in fleets['ships'] if s['groups']==['后排']][:2]
            front=next(s for s in fleets['ships'] if s['groups']==['前排'])
            doc=dict(version=1,plans=[dict(id=pid,name=pid,mode=mode,teams=[dict(id='t',name='队',kind='surface',goal='damage',priority=1,
                slots=[back[0]['id'],back[1]['id'],'',front['id'],'',''])]) for pid,mode in [('first','campaign'),('second','opsi')]])
            post('/api/commander-cats/fleets/save',dict(document=doc,revision=fleets['revision']))
            for pid in ('first','second'):
                result=post('/api/commander-cats/fleets/recommend',dict(planId=pid))
                assert result['recommendations'][pid]['result']['teams'][0]['complete']
                theory=post('/api/commander-cats/fleets/theory',dict(planId=pid));assert theory['teams'][0]['complete']
            saved=get('/api/commander-cats/fleets')['recommendations']
            transfer=post('/api/commander-cats/fleets/export',{})
            preview=post('/api/local-sync/import-preview',dict(transfer=transfer))
            post('/api/local-sync/import-apply',dict(previewId=preview['previewId']))
            exported=post('/api/local-sync/inventory-export',dict(directory=str(base/'exports')))
            subprocess.run([sys.executable,'-X','utf8',str(GAME/'tools/prepare_commander_cat_import.py'),'--output',str(base/'validated'),exported['zip']],check=True,capture_output=True)
            assert post('/api/local-sync/catalog-status',{})['status']=='idle'
            process.terminate();process.wait(timeout=10);process.stdout.close()
            process,url=launch();token=get('/api/app/snapshot')['token']
            assert get('/api/commander-cats/fleets')['recommendations']==saved
            for name,digest in before.items():assert hashlib.sha256((user/'azur_lane'/name).read_bytes()).hexdigest()==digest
            # CSV traversal order must not renumber existing cats or new ones.
            import csv,io
            names={c['id']:c['batchNickname'] for c in snapshot['inventory']}
            assert len(set(names.values()))==len(names)
            inventory_path=user/'azur_lane/commander_cat_inventory.csv'
            original=inventory_path.read_bytes()
            records=list(csv.DictReader(io.StringIO(original.decode('utf-8-sig'))))
            process.terminate();process.wait(timeout=10);process.stdout.close()
            with inventory_path.open('w',encoding='utf-8',newline='') as stream:
                writer=csv.DictWriter(stream,fieldnames=['instance_id','cat_id','nickname','initial_talent_ids'])
                writer.writeheader();writer.writerows(reversed(records))
            process,url=launch()
            reordered=get('/api/commander-cats/snapshot')['inventory']
            assert {c['id']:c['batchNickname'] for c in reordered}==names
            existing=[c['nickname'].removesuffix('成') for c in snapshot['inventory']]
            for c in snapshot['inventory']:
                old=c['nickname'].removesuffix('成')
                stem=re.sub(r'[0-9]+$','',c['batchNickname'])
                if re.fullmatch(re.escape(stem)+r'[1-9][0-9]*',old) and existing.count(old)==1:
                    assert c['batchNickname']==old,(c['id'],old,c['batchNickname'])
            inventory_path.write_bytes(original)
            print('Stable nickname numbers: preserved existing names and unchanged after reversing inventory rows')
            print(f"Windows HTTP: {len(snapshot['inventory'])} cats, {len(fleets['ships'])} ship forms; two plans, recommend, theory, import, export, restart and unchanged inventory/settings passed")
        finally:
            process.terminate();process.wait(timeout=10);process.stdout.close()


if __name__=='__main__':main()

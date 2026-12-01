"""Reuse immutable initial evidence only after a fresh, unique identity match."""
import copy
import hashlib
import json
import re
from .storage import RUNS, INVENTORY
from .recognition import read_csv
from .verification import automatically_verified, record_digest, VERSION


def identity(row):
    return row['cat_id']['value'], row['nickname']['value']


class EvidenceCache:
    def __init__(self, serial):
        self.rows={}
        local=read_csv(INVENTORY) if INVENTORY.exists() else []
        groups={}
        for r in local:groups.setdefault((r['cat_id'],r['nickname']),[]).append(r)
        for path in sorted(RUNS.glob('*/scan.json'),reverse=True):
            try:stage=json.loads(path.read_text(encoding='utf8'))
            except (ValueError,OSError):continue
            if not stage.get('applied') or stage.get('device_serial')!=serial:continue
            for row in stage.get('cats',[]):
                key=identity(row); matches=groups.get(key,[])
                if key in self.rows or len(matches)!=1 or not automatically_verified(row):continue
                if sorted(t['value'] for t in row['initial_talents'])!=sorted(matches[0]['initial_talent_ids'].split(' + ')):continue
                # Follow the original proof instead of building an unbounded
                # chain of snapshots on every daily quick sync.
                if row.get('reuse_initial') and not valid_reuse(row):continue
                source=row.get('reuse_initial',{}).get('source')
                proof_path=RUNS/source if source else path
                try:
                    original=json.loads(proof_path.read_text(encoding='utf8'))
                    source_key=row.get('reuse_initial',{}).get('scan_key',row['scan_key'])
                    proof=next(r for r in original['cats'] if r['scan_key']==source_key)
                    if not automatically_verified(proof):continue
                except (ValueError,OSError,StopIteration):continue
                self.rows[key]=(matches[0],row,proof_path,source_key)

    def matches(self,item,again):
        return (identity(item) in self.rows and identity(item)==identity(again)
                and all(r['nickname'].get('confidence',0)>=.95 and
                        r['cat_id'].get('confidence',0)>=.5 and
                        not re.search(r'[.…。]',r['nickname']['value']) for r in (item,again)))

    def reuse(self,item,directory):
        entry=self.rows.get(identity(item))
        if not entry:return False
        local,old,path,key=entry
        item['initial_talents']=copy.deepcopy(old['initial_talents'])
        item['instance_id']=local['instance_id']
        item['rarity']=copy.deepcopy(old.get('rarity',{}))
        item['reuse_initial']={'source':str(path.relative_to(RUNS)), 'scan_key':key,
            'sha256':hashlib.sha256(path.read_bytes()).hexdigest(), 'instance_id':local['instance_id']}
        image=item.get('identity_image',f'page{item["page"]:02d}-grid.png')
        if (directory/image).is_file():
            item['sync_identity']=dict(image=image,method='detail' if item.get('identity_image') else 'list',
                sha256=hashlib.sha256((directory/image).read_bytes()).hexdigest())
        # Old training state is never advertised as current after quick sync.
        item['current_evidence']={'verified':False,'ids':[], 'images':{},
            'error':'快速同步仅复用永久初始天赋；培养时按需读取当前天赋'}
        item['verification']={'version':VERSION,'status':'passed','issues':[], 'digest':record_digest(item)}
        item['needs_review']=''
        return True


def valid_reuse(row):
    proof=row.get('reuse_initial',{})
    path=(RUNS/proof.get('source','')).resolve()
    if not path.is_relative_to(RUNS.resolve()) or not path.is_file():return False
    if hashlib.sha256(path.read_bytes()).hexdigest()!=proof.get('sha256'):return False
    stage=json.loads(path.read_text(encoding='utf8'))
    old=next((r for r in stage['cats'] if r['scan_key']==proof.get('scan_key')),None)
    return bool(old and automatically_verified(old) and old['cat_id']['value']==row['cat_id']['value']
                and sorted(t['value'] for t in old['initial_talents'])==sorted(t['value'] for t in row['initial_talents']))

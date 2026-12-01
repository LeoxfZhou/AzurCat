"""Graduation evidence is derived state, never an inventory/protection field."""
from .storage import RUNTIME,safe_write_json
from datetime import datetime
import json
PATH=RUNTIME/'graduation.json'

def read():return json.loads(PATH.read_text(encoding='utf8')) if PATH.exists() else {}

def fact(cat):return dict(cat_id=cat['cat_id'],initial=sorted(cat['initial']))

def previous(cat):
    value=read().get(cat['id'],{})
    return value if value.get('fact')==fact(cat) else {}

def observe(cat,target,current,complete,evidence,*,return_record=False):
    values=read();old=previous(cat)
    changed=bool(old.get('completed_target') and set(old['completed_target'])!=set(target))
    value=dict(fact=fact(cat),target=target,current=current,evidence=evidence,
               observedAt=datetime.now().astimezone().isoformat(),
               status='target_changed' if changed else 'graduated' if complete else 'growing')
    if old.get('completed_target'):value['completed_target']=old['completed_target']
    elif complete:value['completed_target']=target
    values[cat['id']]=value;safe_write_json(PATH,values)
    return value if return_record else changed


def observe_batch(observations, *, scan_id=None):
    """Validate the whole plan, then persist once; never half-publish a plan."""
    values=read()
    for cat,target,current,complete,evidence in observations:
        old=values.get(cat['id'],{})
        if old.get('fact')!=fact(cat):old={}
        if old.get('completed_target') and set(old['completed_target'])!=set(target):
            raise ValueError(cat['id']+'：已毕业猫的目标路线发生变化，请先确认培养方向')
        value=dict(fact=fact(cat),target=target,current=current,evidence=evidence,
                   status='graduated' if complete else 'growing')
        if scan_id and not any(name.startswith('task-updates/') for name in evidence.get('images', {})):
            value['scan_id']=scan_id
        if old.get('completed_target'):value['completed_target']=old['completed_target']
        elif complete:value['completed_target']=target
        values[cat['id']]=value
    safe_write_json(PATH,values)

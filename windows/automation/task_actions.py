"""Persist submission before clicks; unknown results never auto-repeat."""
import json
from datetime import datetime, date
from .storage import RUNTIME, safe_write_json

PATH=RUNTIME/'task-actions.json'


def read(): return json.loads(PATH.read_text(encoding='utf8')) if PATH.exists() else []


def unresolved(serial):
    return [x for x in read() if x['device']==serial and x['status']=='submitted']


def graduation_names():
    result={}
    for entry in read():
        if entry['status']!='verified':continue
        if entry['kind']=='graduate':result[entry['cat']]=entry['details']['target']
        elif entry['kind']=='reset':result.pop(entry['cat'],None)
    return result


def reset_today(serial,key):
    return any(x['device']==serial and x['cat']==key and x['kind']=='reset' and
               x['date']==date.today().isoformat() and x['status'] in ('submitted','verified') for x in read())


def submit(serial,key,kind,details):
    rows=read()
    if any(x['device']==serial and x['status']=='submitted' for x in rows):
        raise ValueError('上次提交结果待确认，请先核实游戏状态，禁止重复执行')
    entry=dict(id=datetime.now().isoformat(timespec='microseconds'),date=date.today().isoformat(),
               device=serial,cat=key,kind=kind,details=details,status='submitted')
    rows.append(entry);safe_write_json(PATH,rows);return entry['id']


def record_feed_readback(action, serial, key, material, proof):
    rows = read()
    entry = next((item for item in rows if item['id'] == action), None)
    if (not entry or entry['status'] != 'submitted' or entry['kind'] != 'feed' or
            entry['device'] != serial or entry['cat'] != key or entry['details']['material'] != material or
            'local_commit' in entry['details']):
        raise ValueError('陪玩提交记录不匹配，无法保存已验证的读回证据')
    entry['details']['local_commit'] = proof
    safe_write_json(PATH, rows)
    return entry


def verified(key,evidence):
    rows=read();entry=next(x for x in rows if x['id']==key)
    entry.update(status='verified',evidence=evidence);safe_write_json(PATH,rows)


def no_effect(key,reason):
    rows=read();entry=next(x for x in rows if x['id']==key)
    entry.update(status='no_effect',reason=reason);safe_write_json(PATH,rows)

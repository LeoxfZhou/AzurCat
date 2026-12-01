"""Recover permanent initial talents only from a verified reset screenshot."""
import hashlib
import shutil
import cv2
from . import task_actions
from .storage import INVENTORY,RUNS
from .recognition import read_csv


def recover(recognizer,row,serial,destination):
    from .verification import exact_talents
    name=row['nickname']['value'];species=row['cat_id']['value']
    matches=[r for r in read_csv(INVENTORY) if r['nickname']==name and r['cat_id']==species]
    if len(matches)!=1:raise ValueError('冷却中的猫「'+name+'」不能唯一关联库存实例；请先核对同名猫，或等重置倒计时结束后重新扫描')
    local=matches[0]
    actions=[a for a in task_actions.read() if a['kind']=='reset' and a['status']=='verified'
             and a['device']==serial and a['cat']==local['instance_id']]
    if not actions:raise ValueError('「'+name+'」重置冷却中，且没有该实例已验证的重置截图；请等游戏倒计时结束后重新扫描，不能用当前天赋推测初始天赋')
    action=actions[-1]
    relative=action['details'].get('preview_evidence') or action['details']['evidence'].replace('-reset-final-confirm.png','-reset-dialog.png')
    source=(RUNS/relative).resolve()
    if not source.is_relative_to(RUNS.resolve()) or not source.is_file():raise ValueError('初始天赋历史截图缺失')
    image=cv2.imread(str(source));nickname=recognizer.ocr.nickname(image)
    title=recognizer.ocr.consensus(image,(350,90,270,80))
    if not nickname['consistent'] or nickname['value']!=name or not title['consistent'] or '天赋重置' not in title['value']:
        raise ValueError('历史重置截图的昵称或页面未能确认')
    talents=exact_talents(recognizer,image,True)
    if not talents['consistent'] or not talents['icons_consistent'] or set(talents['ids'])!=set(local['initial_talent_ids'].split(' + ')):
        raise ValueError('历史截图与永久初始天赋未能交叉确认')
    shutil.copy2(source,destination)
    row['archived_initial']=dict(action_id=action['id'],instance_id=local['instance_id'],
        device=serial,source=str(source.relative_to(RUNS)),sha256=hashlib.sha256(source.read_bytes()).hexdigest())
    return image


def valid_archive(row,path):
    evidence=row['archived_initial']
    actions=[a for a in task_actions.read() if a['id']==evidence['action_id'] and a['kind']=='reset'
             and a['status']=='verified' and a['cat']==evidence['instance_id'] and a['device']==evidence['device']]
    return len(actions)==1 and hashlib.sha256(path.read_bytes()).hexdigest()==evidence['sha256']

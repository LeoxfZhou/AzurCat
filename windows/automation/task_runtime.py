"""Persistent, exclusive task queue; game actions live in task_device."""
import copy
import hashlib
import json
import re
import time
from datetime import datetime
from urllib.request import urlopen, Request
from urllib.parse import urlencode

from .recognition import ROOT, read_csv
from .storage import INVENTORY, RUNTIME, RUNS, safe_write_json
from .task_policy import DEFAULTS, TASKS, settings, targets_and_protection, task_targets, execution_order

CONFIG=RUNTIME/'tasks.json'
JOURNAL=RUNTIME/'task-journal.json'
USER=INVENTORY.parent
# Enable only after the corresponding real-game readback acceptance has passed.
# These are release gates, never user-overridable request fields.
LIVE_ACCEPTED=frozenset({"scan","lock","lodge","feed","talent"})
# Full-slot replacement still stops before selecting/consuming a talent slot.
PENDING_LIVE_SCENARIOS=("five_slot_replacement",)


def read_json(path, default):
    return json.loads(path.read_text(encoding='utf8')) if path.exists() else copy.deepcopy(default)


def configuration(): return settings(read_json(CONFIG,DEFAULTS))


def store_configuration(value):
    value=settings(value);safe_write_json(CONFIG,value);return value


def signature():
    paths=[INVENTORY,USER/'fleet_plans.json',USER/'fleet_recommendations.json',CONFIG]
    return {p.name:hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None for p in paths}


def context(origin, config):
    if not re.fullmatch(r'http://127\.0\.0\.1:\d{1,5}',origin): raise ValueError('请从本机 AzurCat 网页启动')
    before=signature()
    with urlopen(origin+'/api/commander-cats/snapshot',timeout=60) as response: snapshot=json.load(response)
    with urlopen(origin+'/api/commander-cats/fleets',timeout=60) as response: fleets=json.load(response)
    cats=[dict(id=c['id'],cat_id=c['catId'],nickname=c['nickname'],initial=c['initialIds'],
               fixed=c['fixed'],grade=c['feasibilityTier'],target=c['trainingPlan']['targetTalentIds'],
               suggested_name=c['batchNickname']) for c in snapshot['inventory']]
    actual={r['instance_id']:(r['cat_id'],r['nickname'],sorted(r['initial_talent_ids'].split(' + '))) for r in read_csv(INVENTORY)}
    received={c['id']:(c['cat_id'],c['nickname'],sorted(c['initial'])) for c in cats}
    if actual!=received or before!=signature(): raise ValueError('读取期间库存或编队发生变化，请重新开始')
    if fleets.get('warning'): raise ValueError(fleets['warning'])
    targets,protected,routes,selected=targets_and_protection(cats,fleets['document'],fleets['recommendations'],config)
    for c in cats:
        if c['id'] not in routes: routes[c['id']]=c['target']
    # An extra talent-training target must not become feed material earlier in
    # this queue. Automatic lodge fillers do not receive extra protection.
    material_protected=set(protected)
    for task in ('feed','talent'):
        if task in config['enabled']:
            material_protected.update(task_targets(cats,selected,config,task))
    return dict(cats=cats,targets=targets,protected=sorted(protected),material_protected=sorted(material_protected),
                routes=routes,selected=selected,signature=before)


class Assistance(RuntimeError): pass
class ConfirmationRequired(Assistance): pass


def refresh_scan_recommendations(origin):
    if not re.fullmatch(r'http://127\.0\.0\.1:\d{1,5}',origin):raise ValueError('请从本机网页扫描')
    with urlopen(origin+'/api/commander-cats/fleets',timeout=60) as response:fleets=json.load(response)
    if fleets.get('warning'):raise ValueError(fleets['warning'])
    plans=fleets['document']['plans']
    if plans and any(not fleets['recommendations'].get(p['id']) or fleets['recommendations'][p['id']].get('stale') for p in plans):
        with urlopen(origin+'/api/commander-cats/snapshot',timeout=60) as response:snapshot=json.load(response)
        payload=urlencode({'payload':json.dumps({'planId':plans[0]['id']})}).encode()
        request=Request(origin+'/api/commander-cats/fleets/recommend',data=payload,
                        headers={'X-Azur-Token':snapshot['token'],'Content-Type':'application/x-www-form-urlencoded'})
        with urlopen(request,timeout=180) as response:result=json.load(response)
        if not result.get('ok'):raise ValueError(result.get('error','跨方案推荐失败'))


class TaskRun:
    def __init__(self,state,origin,confirmed_preview=None,after_scan=False):
        self.state=state;self.origin=origin;self.config=configuration();self.preview=confirmed_preview
        if after_scan:raise ValueError('扫描后只生成统一改名预览，不允许自动启动毕业改名')
        self.run_id='tasks-'+datetime.now().strftime('%Y%m%d-%H%M%S-%f')
        self.directory=RUNS/self.run_id
        self.journal=dict(run_id=self.run_id,status='running',queue=execution_order(self.config['enabled']),
                          current='',done=0,logs=[],settings=self.config,started_at=datetime.now().isoformat())
        self.driver=None
        self.device_serial=None

    def synchronize(self):
        from .device import Scanner
        from .storage import reviewed_inventory, save_inventory
        from .verification import automatically_verified
        from .device_settings import selected_serial
        from . import task_actions
        # Recover a pending mutation against its original evidence before a
        # new sync could mistake it for an externally deleted cat.
        self.device_serial=selected_serial()
        if task_actions.unresolved(self.device_serial):
            self.ctx=context(self.origin,self.config)
            if not self.state.stage or not self.state.stage.get('applied'):
                raise Assistance('上次提交结果待确认，请先恢复原任务证据')
            from .task_device import TaskDevice
            self.driver=TaskDevice(copy.deepcopy(self.state.stage),self)
            self.driver.device.close();self.driver=None
        full='scan' in self.config['enabled']
        self.log('完整扫描：读取初始和当前天赋' if full else '快速同步：匹配昵称和猫种，仅补读未知实例',
                 current='scan' if full else 'sync',step='扫描与库存核对',instance=None)
        before=signature()
        def progress(stage):
            self.state.update_stage(stage)
            count=len(stage['cats'])
            if count!=getattr(self,'_sync_count',-1):
                self._sync_count=count
                self.log(f'同步已确认 {count}/{stage.get("expected_count") or "?"} 个实例')
        stage=Scanner(on_progress=progress,stop_event=self.state.rename_stop,quick=not full).run()
        if stage.get('failure_image'):
            self.journal['image']=stage['run_id']+'/'+stage['failure_image']
        if self.state.rename_stop.is_set():raise Assistance('用户已停止同步，正式库存未替换')
        if before!=signature():raise Assistance('同步期间库存、编队或设置发生变化，正式库存未替换')
        if stage['status']!='complete' or stage.get('release_blocked') or not all(automatically_verified(r) for r in stage['cats']):
            raise Assistance(stage.get('error') or stage.get('release_blocked') or '同步存在未解决实例，正式库存未替换')
        if stage['device_serial']!=selected_serial():raise Assistance('同步期间设备变化')
        rows=reviewed_inventory(stage)
        if rows!=read_csv(INVENTORY):save_inventory(rows)
        stage['applied']=True
        safe_write_json(RUNS/stage['run_id']/'scan.json',stage)
        from .web_sync import after_inventory
        after_inventory(stage['run_id'])
        self.state.update_stage(stage)
        self.log('同步完成，库存与当前实例位置已更新')
        refresh_scan_recommendations(self.origin)
        if full:
            self.rename_stage(stage)
            self.journal['done']+=1
        return stage

    def rename_stage(self,stage):
        from .scan_training import prepare, validate
        from .rename import Renamer, pilot_is_valid
        plan=self.state.prepare_scan(stage,self.origin)
        if plan['status']!='ready':raise Assistance(plan.get('error','改名证据需要补读'))
        pending=[p for p in plan['items'] if p['current']!=p['target']]
        if not pending:
            self.log('昵称已一致，无需修改');return
        pending=validate(stage,pending,'batch')
        self.log(f'按已启用的任务执行统一改名：{len(pending)} 只',current='scan')
        marker=read_json(RUNTIME/'pilot.json',{})
        if not pilot_is_valid(marker,stage['device_serial']):
            result=Renamer(stage,pending[:1],'pilot',stop_event=self.state.rename_stop).run()
            if result['status']!='complete' or not pilot_is_valid(read_json(RUNTIME/'pilot.json',{}),stage['device_serial']):
                raise Assistance(result.get('error') or '单只输入验证未通过，剩余昵称未提交')
            pending=pending[1:]
        if pending:
            result=Renamer(stage,pending,'batch',lambda j:self.log(
                f'统一改名 {len(j["items"])}/{len(pending)}：'+(j['items'][-1]['status'] if j['items'] else '准备')),self.state.rename_stop).run()
            if result['status']!='complete':raise Assistance(result.get('error') or '改名暂停')
            if result.get('cooldown_count'):self.log(result['error'])
        self.state.update_stage(stage)

    def log(self,message,**fields):
        self.journal.update(fields)
        self.journal['logs'].append(dict(time=datetime.now().isoformat(timespec='seconds'),message=message))
        safe_write_json(self.directory/'journal.json',self.journal);safe_write_json(JOURNAL,self.journal)
        with self.state.lock:
            self.state.job=dict(kind='tasks',status=self.journal['status'],error=self.journal.get('error',''),
                                done=self.journal['done'],total=len(self.journal['queue']),current=self.journal['current'])

    def check(self):
        if self.state.rename_stop.is_set(): raise Assistance('用户已停止；再次运行会重新读取游戏状态')
        if signature()!=self.ctx['signature']: raise Assistance('库存、编队或设置已变化，请重新开始任务')

    def run(self):
        try:
            if not self.config['enabled']: raise ValueError('请至少开启一个任务')
            if 'talent' in self.config['enabled'] and self.config['reset_enabled'] and self.config['min_coins'] is None:
                raise ValueError('请先填写最低保留金币；未填写禁止重置')
            pending=[TASKS[k] for k in self.config['enabled'] if k not in LIVE_ACCEPTED]
            if pending:
                raise Assistance('以下新任务尚未完成实机验收，执行入口暂未开放：'+'、'.join(pending)+'。扫描与改名仍可在原入口使用。')
            stage=self.synchronize()
            self.log('读取已同步库存和保存的编队推荐')
            self.ctx=context(self.origin,self.config)
            if not stage or not stage.get('applied') or stage['status']!='complete':
                raise Assistance('请先完成扫描并入库；任务需要本次库存对应的可靠定位证据')
            if not any(k!='scan' for k in self.config['enabled']):
                self.log('完整扫描与改名已完成',status='complete',current='')
                return
            from .task_device import TaskDevice
            self.driver=TaskDevice(stage,self)
            for task in execution_order(self.config['enabled']):
                if task=='scan':continue
                self.check();self.ctx['targets']=task_targets(self.ctx['cats'],self.ctx['selected'],self.config,task)
                self.log('开始：'+TASKS[task],current=task,step=TASKS[task],instance=None,image=None)
                getattr(self.driver,task)()
                self.journal['done']+=1;self.log('完成：'+TASKS[task])
            if any(task in self.config['enabled'] for task in ('talent','feed')):
                self.check()
                from .scan_training import prepare
                self.log('保留培养后的证据与待改名状态',current='')
                if self.driver.stage.get('sync_mode')=='quick':
                    plan=dict(status='deferred',items=[],error='本轮未启用完整扫描并改名；下次启用时统一处理')
                    self.driver.stage['rename_plan']=plan
                    self.driver.publish_stage()
                else:plan=prepare(self.driver.stage,self.origin)
                with self.state.lock:self.state.stage=self.driver.stage
                if plan['status']!='ready':
                    self.log('任务操作已完成；昵称信息待补读，不影响已完成任务：'+plan.get('error',''))
            self.log('所选任务已完成',status='complete',current='')
        except Exception as error:
            status='stopped' if self.state.rename_stop.is_set() else ('awaiting_confirmation' if isinstance(error,ConfirmationRequired) else 'needs_assistance')
            evidence=self.journal.get('image')
            if self.driver:
                try: evidence=self.driver.capture('assistance.png')
                except Exception: pass
            from . import task_actions
            try:
                pending=task_actions.unresolved(self.device_serial) if self.device_serial else []
                if pending:
                    submission='已记录提交，结果待核对'
                    self.journal['instance']=pending[0]['cat']
                else:
                    submission='没有待核对的提交'
            except (ValueError, OSError, KeyError):
                submission='提交记录暂时无法读取'
            phase_context=' · '.join(filter(None,(self.journal.get('step'),self.journal.get('instance'),submission)))
            self.log(f'{phase_context} · {error}',status=status,error=str(error),image=evidence,submission=submission)
        finally:
            if self.driver:
                self.journal['timings']=self.driver.device.timings
                self.driver.device.close()
                safe_write_json(self.directory/'journal.json',self.journal);safe_write_json(JOURNAL,self.journal)


def confirmed_feed(preview_id):
    journal=read_json(JOURNAL,{})
    if journal.get('status')!='awaiting_confirmation' or journal.get('run_id')!=preview_id:
        raise ValueError('陪玩预览已失效，请重新运行')
    preview=read_json(RUNS/preview_id/'feed-preview.json',{})
    if not preview or preview['signature']!=signature():raise ValueError('预览后数据发生变化，请重新运行')
    if preview.get('confirmed'):raise ValueError('陪玩预览已使用，请重新运行')
    preview['confirmed']=True
    safe_write_json(RUNS/preview_id/'feed-preview.json',preview)
    return preview


def snapshot():
    value=read_json(JOURNAL,dict(status='idle',logs=[],queue=[]))
    return dict(config=configuration(),journal=value,available_tasks=sorted(LIVE_ACCEPTED),
                pending_live_scenarios=list(PENDING_LIVE_SCENARIOS),
                plans=[dict(id=p['id'],name=p['name']) for p in read_json(USER/'fleet_plans.json',{'plans':[]})['plans']])

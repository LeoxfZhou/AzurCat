"""Run the one-material live acceptance explicitly approved in this chat.
Permanent task configuration is never modified. Every retry revalidates facts.
"""
import argparse,json,threading
from datetime import datetime
from types import SimpleNamespace
from . import task_runtime
from .task_device import TaskDevice
from .task_policy import feeding_plan
from .storage import RUNS,RUNTIME,safe_write_json
from .recognition import ROOT

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--origin',required=True);args=parser.parse_args()
    approval=json.loads((ROOT/'automation/reports/live-acceptance-20261008/single-feed-approval.json').read_text(encoding='utf-8'))
    target=approval['target'];materials=approval['materials']
    if target!='CAT0041' or materials!=['CAT0072']:raise ValueError('超出本次用户明确批准的单批范围')
    state=SimpleNamespace(rename_stop=threading.Event(),lock=threading.RLock(),job={})
    run=task_runtime.TaskRun(state,args.origin)
    run.run_id='acceptance-feed-one-'+datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    run.directory=RUNS/run.run_id;run.journal.update(run_id=run.run_id,queue=['feed'],current='feed',acceptance=True)
    run.ctx=task_runtime.context(args.origin,run.config)
    cats={c['id']:c for c in run.ctx['cats']}
    for key in [target]+materials:
        if key not in cats:raise ValueError('已批准实例不再存在，禁止重复消耗')
        for field in ('cat_id','nickname','initial','grade'):
            if cats[key][field]!=approval['facts'][key][field]:raise ValueError('批准后猫的事实变化')
    run.ctx['protected']=sorted(set(run.ctx['protected'])|set(run.ctx['targets']))
    run.ctx['targets']=[target]
    stage=json.loads((RUNS/(RUNTIME/'current_run.txt').read_text().strip()/'scan.json').read_text(encoding='utf-8'))
    original=run.log
    def log(message,**fields):original(message,**fields);print(message,flush=True)
    run.log=log
    try:
        run.log('单批已获用户批准：CAT0041 仅使用 CAT0072')
        run.driver=TaskDevice(stage,run)
        run.driver.skill(target)
        run.driver.select(materials[0])
        plan=feeding_plan([cats[target],cats[materials[0]]],[target],run.ctx['selected'],set(run.ctx['protected']),run.driver.facts,run.config)
        if len(plan)!=1 or plan[0]['target']!=target or plan[0]['materials']!=materials:raise ValueError('实际状态不再满足批准范围或陪玩规则')
        run.preview=dict(device=stage['device_serial'],signature=run.ctx['signature'],plan=plan,approval=approval)
        safe_write_json(run.directory/'approved-preview.json',run.preview)
        run.driver.feed_one(target,materials[0])
        run.log('本次单素材陪玩读回通过',status='complete',done=1)
    except KeyboardInterrupt:
        state.rename_stop.set();run.log('已停止',status='stopped')
    except Exception as error:
        evidence=None
        if run.driver:
            try:evidence=run.driver.capture('assistance.png')
            except Exception:pass
        run.log(str(error),status='needs_assistance',error=str(error),image=evidence)
    finally:
        if run.driver:run.driver.device.close()
        safe_write_json(run.directory/'journal.json',run.journal)
        print('EVIDENCE '+str(run.directory),flush=True)

if __name__=='__main__':main()

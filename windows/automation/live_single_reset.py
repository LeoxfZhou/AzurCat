"""One CAT0015 reset explicitly authorized in chat; no persistent config change."""
import json,threading
from datetime import datetime
from types import SimpleNamespace
from . import task_runtime
from .storage import RUNS,RUNTIME,safe_write_json
from .task_device import TaskDevice


def main():
 origin='http://127.0.0.1:54595'
 state=SimpleNamespace(rename_stop=threading.Event(),lock=threading.RLock(),job={})
 run=task_runtime.TaskRun(state,origin)
 run.config=dict(run.config,min_coins=38000,reset_enabled=True)
 run.reset_approval=dict(target='CAT0015',max_cost=12000,max_resets=1,source='User explicit reply: only CAT0015 once; temporary floor38000; no other extra resets')
 run.ctx=task_runtime.context(origin,run.config)
 if 'CAT0015' not in run.ctx['selected']:raise ValueError('目标不再是编队猫')
 run.ctx['targets']=['CAT0015']
 run.run_id='acceptance-reset-one-'+datetime.now().strftime('%Y%m%d-%H%M%S-%f');run.directory=RUNS/run.run_id
 run.journal.update(run_id=run.run_id,queue=['talent'],current='talent',approval=run.reset_approval)
 stage=json.loads((RUNS/(RUNTIME/'current_run.txt').read_text().strip()/'scan.json').read_text(encoding='utf-8'))
 old=run.log
 def log(message,**fields):old(message,**fields);print(message,flush=True)
 run.log=log
 try:
  run.log('本次仅批准 CAT0015 一次重置，最多12000金币；临时下限38000，长期设置不变')
  run.driver=TaskDevice(stage,run);run.driver.talent()
  run.log('本次单猫执行结束，检查实际覆盖场景',status='complete',done=1)
 except Exception as error:
  evidence=run.driver.capture('assistance.png') if run.driver else None
  run.log(str(error),status='needs_assistance',error=str(error),image=evidence)
 finally:
  if run.driver:run.driver.device.close()
  safe_write_json(run.directory/'journal.json',run.journal)
  print('EVIDENCE '+str(run.directory),flush=True)

if __name__=='__main__':main()

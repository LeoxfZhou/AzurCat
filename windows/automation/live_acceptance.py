"""Developer live acceptance runner. Does not change production release gates.

Uses production decisions and device transactions; preserves evidence on errors.
Run only when the normal service is idle. Feed remains preview-only unless an
explicit previously reviewed preview is supplied. Ctrl+C stops before next input.
"""
import argparse
import copy
import json
import threading
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from urllib.request import Request,urlopen
from . import task_runtime
from .task_policy import task_targets
from .storage import RUNTIME,RUNS,safe_write_json
from .task_device import TaskDevice


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--origin',required=True)
    parser.add_argument('--task',required=True,choices=['lock','talent','feed','lodge','index','lock-cycle','verify-renamed'])
    parser.add_argument('--target')
    parser.add_argument('--confirmed-preview')
    parser.add_argument('--preview-only',action='store_true',help='Read levels/skills and generate feed preview; never call feed or feed_one')
    args=parser.parse_args()
    if args.preview_only and (args.task!='feed' or args.confirmed_preview):raise ValueError('预览模式不可提交消耗')
    if args.task=='feed' and not args.confirmed_preview and not args.preview_only:raise ValueError('未确认陪玩时必须显式使用 --preview-only')
    headers={'X-Azur-Automation':(RUNTIME/'token.txt').read_text().strip()}
    with urlopen(Request('http://127.0.0.1:8765/api/status',headers=headers),timeout=10) as response:status=json.load(response)
    if status['job']['status']=='running':raise ValueError('正常任务正在运行，不能同时验收')
    stage=copy.deepcopy(status.get('stage'))
    # A separate acceptance process persists newer readback evidence on disk.
    # The idle web process may still hold the pre-acceptance copy in memory.
    if stage:
        saved=RUNS/stage['run_id']/'scan.json'
        if saved.exists():stage=json.loads(saved.read_text(encoding='utf-8'))
    if not stage or stage.get('status')!='complete' or not stage.get('applied'):raise ValueError('请先扫描并校验入库')
    state=SimpleNamespace(rename_stop=threading.Event(),lock=threading.RLock(),job={})
    run=task_runtime.TaskRun(state,args.origin)
    run.run_id='acceptance-'+datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    run.directory=RUNS/run.run_id
    run.journal.update(run_id=run.run_id,queue=[args.task],current=args.task,acceptance=True)
    run.ctx=task_runtime.context(args.origin,run.config)
    run.ctx['targets']=task_targets(run.ctx['cats'],run.ctx['selected'],run.config,'lodge' if args.task in ('index','lock-cycle','verify-renamed') else args.task)
    if args.target:
        if args.task not in ('talent','feed') or args.target not in run.ctx['targets']:raise ValueError('目标不在已授权培养范围')
        if args.task=='feed':run.ctx['protected']=sorted(set(run.ctx['protected'])|set(run.ctx['targets']))
        run.ctx['targets']=[args.target]
    if args.confirmed_preview:
        path=Path(args.confirmed_preview).resolve()
        if args.task!='feed' or not path.is_relative_to(RUNS.resolve()) or path.name!='feed-preview.json':raise ValueError('无效陪玩预览')
        preview=json.loads(path.read_text(encoding='utf8'))
        if preview.get('confirmed') or preview['signature']!=run.ctx['signature']:raise ValueError('预览失效或已使用')
        run.preview=preview
        safe_write_json(path,dict(preview,confirmed=True))
    original_log=run.log
    def log(message,**fields):
        original_log(message,**fields)
        print(message,flush=True)
    run.log=log
    try:
        run.log('开始实机验收：'+args.task)
        run.driver=TaskDevice(stage,run)
        if args.task=='verify-renamed':
            run.driver.select('CAT0081')
            run.log('已直接定位改名后的 CAT0081，未重新扫描')
        elif args.task=='lock-cycle':
            if 'CAT0020' in run.ctx['protected']:raise ValueError('测试猫已受保护')
            run.driver.ensure_lock('CAT0020',True)
            run.driver.ensure_lock('CAT0020',False)
        elif args.task=='index':
            from .task_index import refresh
            refresh(run.driver)
        elif args.preview_only:
            preview=run.driver.prepare_feed()
            if preview['plan']:raise task_runtime.ConfirmationRequired('陪玩只读预览已生成；本入口不提交任何消耗，请核对整批名单。')
        else:
            getattr(run.driver,args.task)()
        run.log('本次实机执行读回通过；仍需核对覆盖场景后开放功能',status='complete',done=1)
    except KeyboardInterrupt:
        state.rename_stop.set();run.log('验收已停止',status='stopped')
    except Exception as error:
        evidence=None
        if run.driver:
            try:evidence=run.driver.capture('assistance.png')
            except Exception:pass
        run.log(str(error),status='awaiting_confirmation' if isinstance(error,task_runtime.ConfirmationRequired) else 'needs_assistance',error=str(error),image=evidence)
    finally:
        if run.driver:run.driver.device.close()
        safe_write_json(run.directory/'journal.json',run.journal)
        print('EVIDENCE '+str(run.directory),flush=True)

if __name__=='__main__':main()

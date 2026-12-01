"""Bounded developer acceptance runner; never confirms a feed preview.

Uses the same identity, budget and journal checks as the application. This
command validates a task before its web release gate is opened.
"""
import argparse
import copy
import json
import threading
from types import SimpleNamespace
from .storage import RUNTIME,RUNS,safe_write_json
from .task_runtime import TaskRun,context,signature,ConfirmationRequired
from .task_device import TaskDevice


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('task',choices=['observe','lock','lodge','talent','feed','graduate'])
    parser.add_argument('--origin',required=True)
    parser.add_argument('--plan',help='兼容旧验收命令；当前始终使用所有方案')
    parser.add_argument('--cat')
    parser.add_argument('--minimum-coins',type=int)
    args=parser.parse_args()
    if args.cat and args.task=='lock':parser.error('锁定同步作用于完整库存，不能指定单只')
    run_id=(RUNTIME/'current_run.txt').read_text().strip()
    stage=json.loads((RUNS/run_id/'scan.json').read_text(encoding='utf8'))
    if not stage.get('applied') or stage['status']!='complete':raise ValueError('扫描尚未完整入库')
    state=SimpleNamespace(stage=stage,lock=threading.RLock(),rename_stop=threading.Event(),job={})
    run=TaskRun(state,args.origin)
    run.config.update(enabled=[args.task] if args.task!='observe' else [],
                      min_coins=args.minimum_coins,reset_enabled=args.minimum_coins is not None)
    run.journal['queue']=run.config['enabled']
    run.ctx=context(args.origin,run.config)
    if args.cat:
        if args.cat not in run.ctx['targets']:raise ValueError('验收猫不在选定培养方案内')
        run.ctx['targets']=[args.cat]
        if args.task=='feed':run.ctx['selected']=[args.cat]
    run.log('开发实机验收：'+args.task,current=args.task)
    device=None
    try:
        device=TaskDevice(copy.deepcopy(stage),run);run.driver=device
        if args.task=='observe':
            key=args.cat or run.ctx['targets'][0]
            device.select(key);device.device.click(53,350)
            print(json.dumps(dict(id=key,result=device.current_talents(key)),ensure_ascii=False))
            device.device.click(42,30)
        else:getattr(device,args.task)()
        run.log('本次实机操作完成',status='complete')
    except Exception as error:
        if device:
            try:run.journal['image']=device.capture('acceptance-error.png')
            except Exception:pass
        run.log(str(error),status='awaiting_confirmation' if isinstance(error,ConfirmationRequired) else 'needs_assistance',error=str(error));raise
    finally:
        if device:
            run.journal['timings']=dict(device.device.timings,ocr_cache_hits=device.recognizer.ocr.cache_hits)
            safe_write_json(run.directory/'journal.json',run.journal)
            device.device.close()
        print(str(run.directory))


if __name__=='__main__':main()

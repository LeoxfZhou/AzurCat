"""Explicit read-only game positioning acceptance; never runs the task queue."""
import hashlib
import json
import re
import threading
from datetime import datetime
from types import SimpleNamespace
from urllib.request import Request,urlopen
from .device import Device
from .recognition import Recognizer,read_csv
from .storage import RUNTIME,RUNS,INVENTORY,safe_write_json
from .rename import Renamer
from .task_device import TaskDevice
from .task_index import refresh,locate


def main():
    request=Request('http://127.0.0.1:8765/api/status',headers={
        'X-Azur-Automation':(RUNTIME/'token.txt').read_text().strip()})
    with urlopen(request,timeout=10) as response:status=json.load(response)
    if status['job']['status']=='running':raise RuntimeError('自动化正在运行，停止验收')
    stage=status['stage'];before=INVENTORY.read_bytes()
    directory=RUNS/('position-acceptance-'+datetime.now().strftime('%Y%m%d-%H%M%S'))
    directory.mkdir()
    stop=threading.Event()
    def check():
        if (directory/'STOP').exists():stop.set();raise RuntimeError('验收已停止')
    def log(message):
        print(message,flush=True)
        with (directory/'log.txt').open('a',encoding='utf-8') as f:f.write(message+'\n')
    d=TaskDevice.__new__(TaskDevice);d.stage=stage;d.recognizer=Recognizer();d.facts={}
    d.run=SimpleNamespace(directory=directory,check=check,log=log)
    d.cats={r['instance_id']:dict(nickname=r['nickname'],cat_id=r['cat_id']) for r in read_csv(INVENTORY)}
    if set(d.cats)!={r['instance_id'] for r in stage['cats']}:raise RuntimeError('库存与扫描实例不同')
    d.device=Device(stop_event=stop)
    try:
        d.nav=Renamer.__new__(Renamer);d.nav.stage=stage;d.nav.recognizer=d.recognizer;d.nav.device=d.device
        d.nav.stop_event=stop;d.nav.current_page=None;d.nav._capture=d.screen
        d.publish_stage=lambda:safe_write_json(directory/'verified-stage.json',d.stage)
        d.current_talents=lambda *_:(_ for _ in ()).throw(RuntimeError('本次验收不打开天赋页'))
        d.nav._enter_cattery()
        image=d.screen('start.png');counter=d.recognizer.ocr.consensus(image,(710,550,120,44))
        match=re.fullmatch(r'(\d+)/(\d+)',counter['value'].replace(' ',''))
        if not counter['consistent'] or not match or int(match[1])!=len(d.cats):raise RuntimeError('当前猫数与库存不符')
        refresh(d)
        # Revisit a middle-page cat with the saved per-transition drag steps.
        d.nav._verify_position(dict(id='CAT0003',current=d.cats['CAT0003']['nickname']))
        log('CAT0003：新索引精确定位通过')
        locate(d,'CAT0003');log('CAT0003：当前位置局部定位通过')
        if INVENTORY.read_bytes()!=before:raise RuntimeError('验收期间库存变化')
        safe_write_json(directory/'result.json',dict(ok=True,count=len(d.stage['cats']),
            inventory_sha256=hashlib.sha256(before).hexdigest(),game_actions='navigation_only'))
        log('定位验收完成，库存未改变：'+str(directory))
    finally:d.device.close()


if __name__=='__main__':main()

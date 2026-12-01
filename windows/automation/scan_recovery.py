"""Bounded recovery of specific cats, never another full warehouse traversal."""
import copy
import shutil
from datetime import datetime
from .device import Device,Scanner,FIXED
from .rename import Renamer
from .recognition import read_csv
from .storage import RUNS,safe_write_json
from .verification import audit_record,automatically_verified,record_digest
from .scan_training import repair_evidence


def recover(stage,recognizer,stop_event,progress=lambda message:None):
    repair_evidence(stage,recognizer,stop_event)
    pending=[r for r in stage['cats'] if not r.get('current_evidence',{}).get('verified')]
    if not pending:return
    device=Device(serial=stage['device_serial'],stop_event=stop_event)
    try:
        nav=Renamer.__new__(Renamer)
        nav.device=device;nav.recognizer=recognizer;nav.stage=stage;nav.current_page=None;nav.stop_event=stop_event
        for original in pending:
            if not automatically_verified(original):raise ValueError('初始天赋尚未校验，不能自动关联失败实例')
            expected=(original['cat_id']['value'],original['nickname']['value'],sorted(t['value'] for t in original['initial_talents']))
            for attempt in range(3):
                device.check_stop()
                key=original.get('instance_id',original.get('scan_key'))
                progress(f'自动补读 {key} · 第 {attempt+1}/3 次')
                folder='recovery-'+datetime.now().strftime('%Y%m%d-%H%M%S-%f')
                directory=RUNS/stage['run_id']/folder;directory.mkdir(parents=True)
                page=original['page'];grid=f'page{page:02d}-grid.png'
                shutil.copy2(RUNS/stage['run_id']/original.get('position_grid_image',grid),directory/grid)
                scanner=Scanner.__new__(Scanner);scanner.device=device;scanner.recognizer=recognizer
                scanner.run_dir=directory;scanner.fixed_ids={r['cat_id'] for r in read_csv(FIXED) if r['level']=='0'}
                nav._capture=scanner._capture
                nav._move_to_page(page)
                row=copy.deepcopy(original)
                row.pop('position_grid_image',None)
                row.pop('nickname_image',None);row.pop('nickname_proof',None)
                scanner._detail(row,page)
                audit_record(recognizer,row,directory)
                actual=(row['cat_id']['value'],row['nickname']['value'],sorted(t['value'] for t in row['initial_talents']))
                if actual!=expected:raise ValueError(f'{key} 的位置或原始事实变化，自动补读停止')
                if automatically_verified(row) and row.get('current_evidence',{}).get('verified'):
                    row['position_grid_image']=folder+'/'+grid
                    for field in ('detail_image','talents_image','initial_image'):
                        if row.get(field):row[field]=folder+'/'+row[field]
                    row['current_evidence']['images']={folder+'/'+name:digest for name,digest in row['current_evidence']['images'].items()}
                    row['verification']['digest']=record_digest(row)
                    original.clear();original.update(row)
                    safe_write_json(RUNS/stage['run_id']/'scan.json',stage)
                    progress(f'{key} 自动补读通过')
                    break
            else:raise ValueError(f'{key} 自动定位补读三次仍失败，请保持该猫天赋页以便检查')
    finally:device.close()

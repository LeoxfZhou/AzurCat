"""One-visit talent evidence and offline, confirmation-only rename planning."""
import hashlib
import re
import cv2
from . import task_runtime, graduation_state
from .recognition import read_csv, TALENTS
from .storage import RUNS, INVENTORY, safe_write_json
from .nickname_rules import safe_name
from .task_policy import chains, graduated, graduation_name
from .task_vision import page_talents, empty_slots


def capture_current(scanner, row, page):
    """Called while this cat's talent page is already open; never learns/resets."""
    seen=set(); empty=0; images={};frames=[]
    for position in ('top','bottom','bottom-retry1','bottom-retry2'):
        name=f"page{page:02d}-slot{row['slot']:02d}-current-{position}.png"
        for retry in range(3):
            attempt_name=name if retry==0 else name.replace('.png',f'-read-retry{retry}.png')
            image=scanner._capture(attempt_name)
            if scanner.recognizer.page(image)!='talents':
                raise RuntimeError('读取当前天赋时页面变化，停止扫描')
            try:
                detected=page_talents(scanner.recognizer,image)
                name=attempt_name
                break
            except ValueError as exc:
                row.setdefault('current_read_errors',[]).append(dict(image=attempt_name,error=str(exc)))
                if retry==2:
                    scanner.stage['unresolved_talents']=dict(page=page,slot=row['slot'],
                        attempts=list(row['current_read_errors']))
                    raise
        seen.update(detected)
        empty=max(empty,empty_slots(scanner.recognizer,image))
        frames.append(image)
        images[name]=hashlib.sha256((scanner.run_dir/name).read_bytes()).hexdigest()
        valid=len(chains(seen,scanner.recognizer.talents))==len(seen) and len(seen)+empty==5
        if position!='top' and valid:break
        if position!='bottom-retry2':scanner.device.swipe(1010,515,1010,205,650)
    valid=len(chains(seen,scanner.recognizer.talents))==len(seen) and len(seen)+empty==5
    row['current_evidence']=dict(ids=sorted(seen),verified=valid,images=images,empty_slots=empty,
        error='' if valid else '当前天赋槽仍未读齐，等待自动定位该猫补读')
    # Stay at the bottom, where the reset entry is located. The caller reuses
    # the saved top image for initial talents of cats with no spent points.
    return [frames[0],frames[-1]]


def repair_evidence(stage,recognizer,stop_event=None):
    """Retry only failed current readings from immutable local screenshots."""
    from .verification import automatically_verified, record_digest
    repaired=0
    for row in stage['cats']:
        if stop_event is not None and stop_event.is_set():raise ValueError('用户已停止重新识别')
        evidence=row.get('current_evidence',{})
        if evidence.get('verified') or not evidence.get('images'):continue
        if not automatically_verified(row):continue  # Keep ordinary initial-talent review issues intact.
        seen=set();empty=0
        fixed_image=None
        for name,digest in evidence['images'].items():
            path=(RUNS/stage['run_id']/name).resolve()
            if not path.is_relative_to((RUNS/stage['run_id']).resolve()) or hashlib.sha256(path.read_bytes()).hexdigest()!=digest:
                raise ValueError('保存的截图发生变化，不能用作恢复证据')
            image=cv2.imread(str(path))
            if evidence.get('source')=='fixed_growth_at_verified_level':
                from .device import FIXED
                if image is None or recognizer.page(image)!='cattery' or not any(
                        r['cat_id']==row['cat_id']['value'] for r in read_csv(FIXED)):
                    raise ValueError('固定猫缺少已校验的详情截图')
                fixed_image=image
                continue
            if image is None or recognizer.page(image)!='talents':raise ValueError('缺少完整当前天赋页截图')
            seen.update(page_talents(recognizer,image));empty=max(empty,empty_slots(recognizer,image))
        if fixed_image is not None:
            from types import SimpleNamespace
            capture_fixed(SimpleNamespace(recognizer=recognizer,run_dir=RUNS/stage['run_id']),row,fixed_image,FIXED)
            row['verification']['digest']=record_digest(row)
            repaired+=int(row['current_evidence']['verified'])
            continue
        valid=len(chains(seen,recognizer.talents))==len(seen) and len(seen)+empty==5
        evidence.update(ids=sorted(seen),empty_slots=empty,verified=valid,
                        error='' if valid else '已有截图仍未读齐五槽，请提供该猫完整天赋页截图；不要重复扫描全仓')
        row['verification']['digest']=record_digest(row)
        repaired+=int(valid)
    return repaired


def capture_fixed(scanner,row,detail,fixed_path):
    reading=scanner.recognizer.ocr.level(detail)
    match=re.fullmatch(r'LV[.]?(\d+)',reading['value'].replace(' ','').upper())
    level=int(match[1]) if match and reading['consistent'] else None
    routes=[r for r in read_csv(fixed_path) if r['cat_id']==row['cat_id']['value']
            and level is not None and int(r['level'])<=level]
    ids=max(routes,key=lambda r:int(r['level']))['talent_ids'].split(' + ') if routes else []
    valid=bool(ids) and level is not None and 1<=level<=30
    row['current_evidence']=dict(ids=ids,verified=valid,level=level,source='fixed_growth_at_verified_level',
        images={row['detail_image']:hashlib.sha256((scanner.run_dir/row['detail_image']).read_bytes()).hexdigest()},
        error='' if valid else '固定猫等级未能可靠读取，不能判断已解锁天赋')


def build(stage,ctx,config,talents):
    rows={r.get('instance_id'):r for r in stage['cats']}
    items=[];observations=[]
    for cat in ctx['cats']:
        row=rows.get(cat['id'])
        if not row or row['cat_id']['value']!=cat['cat_id'] or sorted(t['value'] for t in row['initial_talents'])!=sorted(cat['initial']):
            raise ValueError(cat['id']+'：扫描证据与库存身份不一致')
        evidence=row.get('current_evidence',{})
        if not evidence.get('verified'):
            raise ValueError(cat['id']+'：'+evidence.get('error','旧扫描没有当前天赋证据，请重新进行一次完整扫描'))
        for name,digest in evidence['images'].items():
            path=(RUNS/stage['run_id']/name).resolve()
            if not path.is_relative_to((RUNS/stage['run_id']).resolve()) or hashlib.sha256(path.read_bytes()).hexdigest()!=digest:
                raise ValueError(cat['id']+'：当前天赋截图发生变化')
        target=ctx['routes'][cat['id']]
        complete=graduated(evidence['ids'],target,talents)
        observations.append((cat,target,evidence['ids'],complete,evidence))
        name=safe_name(cat['suggested_name'])
        if complete and config['scan_graduate']:name=graduation_name(name)
        if not name or len(name)>8:raise ValueError(cat['id']+'：建议昵称超过游戏长度限制，请先讨论命名方式')
        items.append(dict(id=cat['id'],current=cat['nickname'],target=name,graduated=complete,strict_target=True))
    if len({p['target'] for p in items})!=len(items):raise ValueError('建议昵称重复，请先调整命名规则')
    graduation_state.observe_batch(observations, scan_id=stage['run_id'])
    return dict(status='ready',items=items,signature=ctx['signature'],facts={c['id']:[c['cat_id'],sorted(c['initial'])] for c in ctx['cats']})


def prepare(stage,origin):
    try:
        task_runtime.refresh_scan_recommendations(origin)
        config=task_runtime.configuration()
        ctx=task_runtime.context(origin,config)
        plan=build(stage,ctx,config,{r['talent_id']:r for r in read_csv(TALENTS)})
    except Exception as error:
        plan=dict(status='needs_assistance',error=str(error),items=[])
    stage['rename_plan']=plan
    safe_write_json(RUNS/stage['run_id']/'scan.json',stage)
    return plan


def validate(stage,requested,mode):
    plan=stage.get('rename_plan',{})
    if plan.get('status')!='ready':raise ValueError(plan.get('error','请先完成一次包含当前天赋的扫描'))
    now=task_runtime.signature()
    if any(now.get(k)!=v for k,v in plan['signature'].items() if k!=INVENTORY.name):
        raise ValueError('编队或设置已变化，预览已失效，请点击“复用截图 · 重新识别与生成预览”，无需重新扫描')
    actual={r['instance_id']:r for r in read_csv(INVENTORY)}
    if set(actual)!=set(plan['facts']):raise ValueError('库存实例已变化，请重新扫描')
    for key,fact in plan['facts'].items():
        r=actual[key]
        if [r['cat_id'],sorted(r['initial_talent_ids'].split(' + '))]!=fact:raise ValueError('库存天赋已变化，请重新扫描')
    pending={}
    for p in plan['items']:
        name=actual[p['id']]['nickname']
        if name==p['target']:continue
        if name!=p['current']:raise ValueError('库存昵称与预览不一致，请重新扫描')
        pending[p['id']]=p
    selected=[]
    for p in requested:
        expected=pending.get(p.get('id'))
        if not expected or any(p.get(k)!=expected[k] for k in ('id','current','target')):raise ValueError('改名内容与统一预览不一致')
        selected.append(dict(expected))
    if mode=='batch' and {p['id'] for p in selected}!=set(pending):raise ValueError('请确认整批统一改名清单')
    return selected

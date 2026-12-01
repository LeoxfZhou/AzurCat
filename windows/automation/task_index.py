"""Refresh positions after a verified inventory mutation; never reread initial talents."""
import copy
from datetime import datetime
import cv2
from .device import scroll_cattery_to_top,align_cattery_grid,visible_grid_items,save_image,same_grid_order
from .rename import restore_rename_grid,GridPositionError
from .portrait import candidates
from .storage import RUNS
from .verification import record_digest
from .task_runtime import Assistance


def locate(d,key):
    """Find one current identity after a deletion, without publishing guessed slots."""
    import re
    name=d.cats[key]['nickname'];species=d.cats[key]['cat_id']
    if sum(c['nickname']==name and c['cat_id']==species for c in d.cats.values())!=1:
        # Keep the existing full fingerprint path for genuine duplicate names.
        refresh(d)
        d.nav._verify_position(dict(id=key,current=name))
        return d.screen(key+'-located.png')
    d.nav._enter_cattery()
    selected=d.screen(key+'-locate-selected.png')
    if d.recognizer.page(selected)=='cattery':
        reading=d.recognizer.ocr.nickname(selected);portraits=candidates(selected)
        if (reading.get('consistent') and reading['value']==name and len(portraits)>1
                and portraits[0]['value']==species and portraits[0]['inliers']>=20
                and portraits[0]['inliers']-portraits[1]['inliers']>=10):
            return selected
    align_cattery_grid(d.device,d.recognizer)
    previous=None
    for page in range(max(18,len(d.cats)+2)):
        if page==1:
            scroll_cattery_to_top(d.device,d.recognizer)
            align_cattery_grid(d.device,d.recognizer)
        d.run.check();image=d.screen(key+f'-locate-{page}.png')
        if d.recognizer.page(image)!='cattery':raise Assistance('按需定位时离开猫窝')
        if page>1 and previous is not None and same_grid_order(d.recognizer,previous,image):break
        for item in visible_grid_items(d.recognizer,image):
            label=re.sub(r'[.…。\s]','',item['nickname']['value'])
            if item['cat_id']['value']!=species:continue
            # A prefix only nominates candidates. Full detail + portrait must
            # independently agree before any write is permitted.
            if label!=name and not (len(label)>=3 and name.startswith(label)):continue
            restore_rename_grid(d.device,image,d.recognizer)
            x,y,w,h=item['bounds'];d.device.click(x+w//2,y+h//2)
            detail=d.screen(key+f'-locate-{page}-{item["slot"]}.png')
            reading=d.recognizer.ocr.nickname(detail);portraits=candidates(detail)
            if (reading.get('consistent') and reading['value']==name and len(portraits)>1
                    and portraits[0]['value']==species and portraits[0]['inliers']>=20
                    and portraits[0]['inliers']-portraits[1]['inliers']>=10):
                return detail
            restore_rename_grid(d.device,image,d.recognizer)
        previous=image
        if page:
            restore_rename_grid(d.device,image,d.recognizer)
            d.device.swipe(1180,450,1180,302,duration=850)
            align_cattery_grid(d.device,d.recognizer)
    # OCR can fail to nominate a truncated label; use the existing bounded
    # full-identity recovery only in that exceptional case.
    refresh(d)
    d.nav._verify_position(dict(id=key,current=name))
    return d.screen(key+'-located.png')


def identity_overlap(before,after):
    """Only exact instance suffix/prefix overlap proves forward continuity."""
    for size in range(min(len(before),len(after)),3,-1):
        if size%4==0 and before[-size:]==after[:size]:return size
    return 0


def _read_page(d,image,page,rows):
    items=visible_grid_items(d.recognizer,image);page_ids=[]
    for item in items:
        d.run.check();name=item['nickname']['value'].replace(' ','');species=item['cat_id']['value']
        matches=[k for k,c in d.cats.items() if c['nickname']==name and c['cat_id']==species]
        if len(matches)!=1 or item['nickname'].get('confidence',0)<.95 or item['cat_id'].get('confidence',0)<.5:
            aligned=restore_rename_grid(d.device,image,d.recognizer)
            if not same_grid_order(d.recognizer,image,aligned):raise Assistance('刷新实例前列表变化')
            x,y,w,h=item['bounds']
            for attempt in range(3):
                d.device.click(x+w//2,y+h//2,pause=1.2)
                detail=d.screen(f'index-{page:02d}-{item["slot"]:02d}-detail.png')
                reading=d.recognizer.ocr.nickname(detail);portraits=candidates(detail)
                if reading['consistent'] and len(portraits)>1 and portraits[0]['inliers']>=20 and portraits[0]['inliers']-portraits[1]['inliers']>=10:
                    name=reading['value'];species=portraits[0]['value']
                    matches=[k for k,c in d.cats.items() if c['nickname']==name and c['cat_id']==species]
                    if matches:break
                restore_rename_grid(d.device,image,d.recognizer)
            else:raise Assistance('无法确认列表中的完整昵称和猫种')
            if len(matches)>1:
                # Distinguish same-species/name instances using existing
                # complete current-talent fingerprints, never list order.
                probe=matches[0];old=copy.deepcopy(d.facts.get(probe))
                d.device.click(53,350);actual,_=d.current_talents(probe)
                if old is None:d.facts.pop(probe,None)
                else:d.facts[probe]=old
                matches=[k for k in matches if rows[k].get('current_evidence',{}).get('verified') and set(rows[k]['current_evidence']['ids'])==set(actual)]
                d.device.click(42,30)
            if len(matches)!=1:raise Assistance('重名实例当前天赋无法唯一关联，停止刷新位置')
            restore_rename_grid(d.device,image,d.recognizer)
        key=matches[0]
        if key in page_ids:raise Assistance('同一页出现重复实例身份')
        page_ids.append(key)
    return items,page_ids


def refresh(driver):
    for attempt in range(2):
        try:return _refresh(driver) if attempt==0 else _refresh(driver,step=74)
        except GridPositionError:
            if attempt:raise
            driver.run.check()
            driver.nav.current_page=None
            driver.run.log('局部恢复未完成，改用小步重叠定位核对一次；不重扫天赋')


def _refresh(driver,step=148):
    d=driver;d.run.check();d.nav._enter_cattery()
    scroll_cattery_to_top(d.device,d.recognizer);align_cattery_grid(d.device,d.recognizer)
    folder='positions-'+datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    root=RUNS/d.stage['run_id']/folder
    rows={r['instance_id']:r for r in d.stage['cats']}
    located={};pages=[];previous_ids=[];previous_image=None
    for page in range(max(18,len(rows))):
        d.run.check();image=d.screen(f'index-{page:02d}.png')
        if d.recognizer.page(image)!='cattery':raise Assistance('刷新位置时页面变化')
        if previous_image is not None and same_grid_order(d.recognizer,previous_image,image):break
        save_image(root/f'page{page:02d}-grid.png',image)
        items,page_ids=_read_page(d,image,page,rows)
        overlap=identity_overlap(previous_ids,page_ids)
        actual_step=step
        if previous_ids and overlap<4:
            # Do not commit a disconnected page. Restore the last proven page
            # and try progressively shorter drags, rechecking exact identities.
            for retry,actual_step in enumerate((max(48,step//2),48),1):
                d.run.log(f'翻页连续性中断，回到上一页小步补找（{retry}/2）')
                restore_rename_grid(d.device,previous_image,d.recognizer)
                d.device.swipe(1180,450,1180,450-actual_step,duration=850)
                align_cattery_grid(d.device,d.recognizer)
                image=d.screen(f'index-{page:02d}-gap-retry{retry}.png')
                items,page_ids=_read_page(d,image,page,rows)
                overlap=identity_overlap(previous_ids,page_ids)
                if 4<=overlap<len(page_ids):break
            else:raise GridPositionError('无法证明翻页连续性，旧索引保持失效')
        save_image(root/f'page{page:02d}-grid.png',image)
        for item,key in zip(items[overlap:],page_ids[overlap:]):
            if key in located:raise Assistance('非相邻重叠位置出现重复实例，不能发布索引')
            located[key]=(page,item['slot'])
        pages.append(dict(image=folder+f'/page{page:02d}-grid.png',visible=len(items),overlap=overlap,scroll_step=actual_step))
        d.run.log(f'刷新列表位置：{len(located)}/{len(rows)}，复用原始天赋证据')
        if len(located)==len(rows):break
        previous_ids=page_ids;previous_image=image
        restore_rename_grid(d.device,image,d.recognizer)
        d.device.swipe(1180,450,1180,450-step,duration=850);align_cattery_grid(d.device,d.recognizer)
    if set(located)!=set(rows):
        missing=sorted(set(rows)-set(located))
        d.run.log(f'已定位 {len(located)}/{len(rows)}，缺失：'+ '、'.join(missing))
        raise GridPositionError('刷新列表位置不完整，缺少：'+'、'.join(missing))
    for key,(page,slot) in located.items():
        rows[key].update(page=page,slot=slot,bounds=[(735,859,990,1118)[slot%4],(143,291,439)[slot//4],88,85],
                         position_grid_image=folder+f'/page{page:02d}-grid.png')
        rows[key]['verification']['digest']=record_digest(rows[key])
    d.stage['cats']=sorted(rows.values(),key=lambda r:(r['page'],r['slot']))
    d.stage.update(pages=pages,position_grid_prefix=folder,positions_stale=False)
    d.publish_stage();d.inventory_moved=False;d.nav.current_page=None
    d.run.log('列表位置刷新完成，未重复读取初始天赋')

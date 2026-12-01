"""Evidence-based device actions for the task queue."""
import re
import hashlib
import json
import shutil
from datetime import datetime
import time
import cv2

from .device import Device, save_image, scroll_cattery_to_top, align_cattery_grid
from .rename import Renamer, GridPositionError
from .recognition import Recognizer, read_csv, TALENTS
from .storage import INVENTORY, RUNS, safe_write_json, save_inventory
from .task_policy import lodge_plan, feeding_plan, graduated, choose_talent, may_reset, chains
from .task_runtime import Assistance, ConfirmationRequired
from .task_vision import number, talent_id, page_talents, reset_cost, empty_slots, feed_state, feed_confirmation, feed_material_busy
from . import task_actions, graduation_state, web_sync


class FeedMaterialUnavailable(Assistance):
    pass


def inventory_fingerprint(rows):
    canonical = sorted(rows, key=lambda row: row['instance_id'])
    return hashlib.sha256(json.dumps(canonical, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


class TaskDevice:
    def __init__(self,stage,run):
        self.run=run;self.stage=stage;self.recognizer=Recognizer();self.device=Device(stop_event=run.state.rename_stop)
        try:
            self._initialize(stage,run)
        except Exception:
            try:
                run.journal['image'] = self.capture('assistance.png')
            except Exception:
                pass
            self.device.close()
            raise

    def _initialize(self,stage,run):
        self.facts={};self.cats={c['id']:c for c in run.ctx['cats']}
        if stage.get('device_serial')!=self.device.serial: raise Assistance('设备已变化，请重新扫描')
        self.nav=Renamer.__new__(Renamer)
        self.nav.stage=stage;self.nav.recognizer=self.recognizer;self.nav.device=self.device
        self.nav.stop_event=run.state.rename_stop;self.nav.current_page=None
        self.nav._capture=lambda name:self.screen(name)
        pending=task_actions.unresolved(self.device.serial)
        if len(pending) == 1 and pending[0].get('details', {}).get('local_commit'):
            self.finish_verified_feed(pending[0])
            pending = []
        # Old records may predate stable IDs. Exact facts can migrate uniquely.
        for row in stage['cats']:
            def same_facts(c):
                return c['cat_id']==row['cat_id']['value'] and c['nickname']==row['nickname']['value'] and sorted(c['initial'])==sorted(t['value'] for t in row['initial_talents'])
            stable_id=row.get('instance_id')
            if stable_id:
                if stable_id not in self.cats or not same_facts(self.cats[stable_id]):
                    raise Assistance('扫描实例事实已变化，请重新扫描：'+stable_id)
            else:
                matches=[c for c in self.cats.values() if same_facts(c)]
                if len(matches)!=1:raise Assistance('旧扫描实例无法唯一关联正式库存，请重新扫描')
                row['instance_id']=matches[0]['id']
        if pending:
            if len(pending)!=1:
                raise Assistance('有多条待确认的游戏提交，请核对动作日志')
            action = pending[0]
            self.step(action['cat'], '核对上次提交')
            if action['kind'] == 'feed':
                recovered = self.recover_pending_feed(action)
            elif action['kind'] in ('reset', 'learn'):
                recovered = self.recover_pending_training(action)
            else:
                recovered = False
            if not recovered:
                raise Assistance('上次游戏提交结果待确认，请先核实对应猫，不能重复执行')
            if any(row['id'] == action['id'] and row['status'] == 'no_effect' for row in task_actions.read()):
                raise Assistance('已核对上一次提交未生效，本轮暂停。检查后可重新开始任务')
        self.inventory_moved=bool(stage.get('positions_stale'))
        self.nav._enter_cattery()
        image=self.screen('initial.png')
        counter=self.recognizer.ocr.consensus(image,(710,550,120,44))
        match=re.fullmatch(r'(\d+)/(\d+)',counter['value'].replace(' ',''))
        if not counter['consistent'] or not match or int(match[1])!=len(self.cats):
            raise Assistance('游戏库存数量与本地不一致，先重新扫描再执行任务')

    def screen(self,name):
        image=self.device.screenshot();save_image(self.run.directory/name,image);return image

    def capture(self,name):
        self.screen(name);return self.run.run_id+'/'+name

    def step(self, key, description):
        self.run.journal.update(step=description, instance=key)

    def wait_for_value(self, name, read, description, first=None):
        last_error = None
        for attempt in range(4):
            self.run.check()
            if attempt:
                time.sleep(.35)
            filename = name if not attempt else name.replace('.png', f'-retry{attempt}.png')
            image = first if attempt == 0 and first is not None else self.screen(filename)
            try:
                value = read(image)
                if value is not None:
                    return image, value
            except ValueError as error:
                last_error = error
        message = description + '，多次截图后仍未确认'
        if last_error:
            message += '：' + str(last_error)
        raise Assistance(message)

    def words(self,image,roi): return self.recognizer.ocr.read(image,roi)

    def click_text(self,image,text,roi):
        hits=[x for x in self.words(image,roi) if x['text'].replace(' ','')==text and x.get('score',0)>=.9]
        if len(hits)!=1: raise Assistance('无法唯一定位按钮「'+text+'」，请保持当前页面以便校准')
        x,y,w,h=hits[0]['box'];self.device.click(int(x+w/2),int(y+h/2))

    def select(self,key):
        self.run.check()
        if getattr(self,'inventory_moved',False):
            # A deletion invalidates old slots, not immutable cat facts. Locate
            # just the requested cat; do not rebuild the whole roster per feed.
            from .task_index import locate
            image=locate(self,key)
            self.observe(key,image)
            return image
        plan=dict(id=key,current=self.cats[key]['nickname'])
        try:
            self.nav._verify_position(plan)
        except GridPositionError:
            # One bounded identity reindex, never accept an approximate position.
            # Failures in portrait/name/duplicate identity checks are not retried.
            self.run.check()
            self.screen(key+'-position-recovery.png')
            self.run.log('旧列表位置不再匹配，先按完整身份局部定位（不重扫天赋）：'+key)
            self.inventory_moved=True
            self.stage['positions_stale']=True
            self.publish_stage()
            from .task_index import locate
            image=locate(self,key)
            self.observe(key,image)
            return image
        image=self.screen(key+'-selected.png')
        self.observe(key,image)
        return image

    def observe(self,key,image):
        level=self.recognizer.ocr.level(image)
        match=re.fullmatch(r'LV\.?([0-9]+)',level['value'].replace(' ','').upper())
        if not level['consistent'] or not match or not 1<=int(match[1])<=30: raise Assistance('等级无法确认：'+key)
        lock=self.recognizer.ocr.consensus(image,(15,475,87,50))
        if not lock['consistent'] or lock['value'].replace(' ','') not in ('锁定','解锁'):
            raise Assistance('锁定按钮无法确认：'+key)
        self.facts.setdefault(key,{}).update(level=int(match[1]),locked=lock['value'].replace(' ','')=='解锁')

    def live_select(self,key):
        from .portrait import candidates
        self.nav._enter_cattery();scroll_cattery_to_top(self.device,self.recognizer)
        align_cattery_grid(self.device,self.recognizer)
        name=self.cats[key]['nickname']
        if sum(c['nickname']==name for c in self.cats.values())!=1:
            raise Assistance('库存变化后昵称不唯一，必须重新扫描定位')
        for _ in range(20):
            self.run.check();image=self.screen(key+'-locate.png')
            hits=[x for x in self.words(image,(722,130,522,420)) if x['text'].replace(' ','')==name and x.get('score',0)>=.9]
            if len(hits)==1:
                x,y,w,h=hits[0]['box']
                if y<200:
                    self.device.swipe(1180,250,1180,400);continue
                if y+h>548:
                    self.device.swipe(1180,490,1180,340);continue
                self.device.click(int(x+w/2),int(y-50))
                selected=self.screen(key+'-relocated.png');portrait=candidates(selected)
                nickname=self.recognizer.ocr.nickname(selected)
                if not nickname['consistent'] or nickname['value']!=name or len(portrait)<2 or portrait[0]['value']!=self.cats[key]['cat_id'] or portrait[0]['inliers']<20 or portrait[0]['inliers']-portrait[1]['inliers']<10:
                    raise Assistance('库存变化后的目标猫身份不能确认')
                return
            if len(hits)>1:raise Assistance('列表目标昵称重复，不能定位')
            self.device.swipe(1180,514,1180,215)
        raise Assistance('未找到目标猫：'+name)

    def ensure_lock(self,key,wanted):
        image=self.select(key)
        if self.facts[key]['locked']==wanted:return
        self.run.log(self.cats[key]['nickname']+('：锁定' if wanted else '：解锁'))
        self.click_text(image,'锁定' if wanted else '解锁',(15,475,87,50))
        checked=self.screen(key+'-lock-after.png')
        label=self.recognizer.ocr.consensus(checked,(15,475,87,50))
        expected='解锁' if wanted else '锁定'
        if not label['consistent'] or label['value'].replace(' ','')!=expected:
            raise Assistance('锁定操作读回失败，暂停检查：'+key)
        self.facts[key]['locked']=wanted
        safe_write_json(self.run.directory/'observed-cats.json',self.facts)

    def lock(self):
        for index,key in enumerate(self.cats,1):
            if index==1 or index%5==0:self.run.log(f'核对锁定 {index}/{len(self.cats)}')
            self.ensure_lock(key,key in self.run.ctx['protected'])
        safe_write_json(self.run.directory/'observed-cats.json',self.facts)

    def left_cells(self,image):
        cells=[]
        for row in range(3):
            for col in range(3):
                x,y=183+col*107,137+row*111
                hsv=cv2.cvtColor(image[y:y+69,x:x+88],cv2.COLOR_BGR2HSV)
                if float((hsv[:,:,1]>70).mean())>.07:cells.append((x,y))
        return cells

    def left_names(self,image):
        known={c['nickname'] for c in self.cats.values()}
        matches=[]
        for row in range(3):
            for col in range(3):
                x,y=183+col*107,137+row*111
                # Empty lodge cells have a plain gray background; occupied
                # cells contain a colored portrait. Unknown occupants block.
                hsv=cv2.cvtColor(image[y:y+69,x:x+88],cv2.COLOR_BGR2HSV)
                occupied=float((hsv[:,:,1]>70).mean())>.07
                if not occupied:continue
                roi=(x-3,y+79,103,25)
                reading=self.recognizer.ocr.consensus(image,roi)
                name=reading['value'].replace(' ','')
                if not reading['consistent'] or name not in known:
                    raise Assistance('猫窝现有成员未能完整识别，尚未提交变更')
                matches.append(dict(text=name,box=list(roi)))
        if len({r['text'] for r in matches})!=len(matches): raise Assistance('猫窝成员昵称不唯一')
        return matches

    def verified_lodge_names(self,image):
        # Confirmation emits stacked care-reward toasts across roster labels.
        # Observe only; never repeat the confirmation while waiting.
        for attempt in range(6):
            try:return {r['text'].replace(' ','') for r in self.left_names(image)}
            except Assistance:
                if attempt==5:
                    raise Assistance('猫窝已提交，成员读回仍受遮挡或无法识别；禁止重复提交，请核对现场')
                self.run.check();time.sleep(1)
                image=self.screen(f'lodge-readback-{attempt}.png')

    def scroll_lodge(self,image,down):
        # The Unity list only accepts drags starting on an actual cat card.
        # Gaps/margins silently ignore swipes, so derive the start from labels.
        points=[]
        for item in self.words(image,(532,180,515,338)):
            x,y,w,h=item['box']
            start=int(y-50)
            end=max(190,min(510,start+(-120 if down else 120)))
            if 195<=start<=485 and abs(end-start)>=60 and w>=40:
                points.append((int(x+w/2),start,end))
        for x,start,end in sorted(points,key=lambda p:p[1],reverse=down)[:3]:
            self.run.check();self.device.swipe(x,start,x,end,800)
            after=self.screen('lodge-scroll-check.png')
            if float(cv2.absdiff(image[185:518,532:1040],after[185:518,532:1040]).mean())>2:
                return True
        return False

    def lodge(self):
        # Levels cannot decrease. A verified level-30 screenshot safely excludes
        # that cat; only prospective occupants need a fresh live level read.
        rows={r['instance_id']:r for r in self.stage['cats']}
        desired=[]
        for index,key in enumerate(self.run.ctx['targets'],1):
            self.run.check()
            if index==1 or index%5==0:
                self.run.log(f'核对猫窝候选 {index}/{len(self.run.ctx["targets"])}，已选 {len(desired)}/8')
            if key not in self.facts and rows[key].get('detail_image'):
                image=cv2.imread(str(RUNS/self.stage['run_id']/rows[key]['detail_image']))
                if image is not None:
                    try:self.observe(key,image)
                    except Assistance:pass
            if self.facts.get(key,{}).get('level')==30:continue
            self.select(key)
            if self.facts[key]['level']<30:desired.append(key)
            if len(desired)==8:break
        self.run.log('猫窝目标：'+ '、'.join(self.cats[k]['nickname'] for k in desired))
        if not desired:
            self.run.log('没有需要升级的目标猫，清空猫窝中的满级成员')
        self.nav._enter_cattery();self.device.click(867,624)
        image=self.screen('lodge.png');self.click_text(image,'批量管理',(900,550,165,63))
        image=self.screen('lodge-management.png')
        expected={self.cats[k]['nickname'] for k in desired}
        try:already={r['text'].replace(' ','') for r in self.left_names(image)}==expected
        except Assistance:already=False
        if already:
            self.run.log('猫窝成员已符合目标，无需重复调整')
            self.device.click(1050,151);self.device.click(1023,135);return
        # Replace the draft roster; nothing is published until verified below.
        for _ in range(8):
            cells=self.left_cells(image)
            if not cells: break
            # Clearing the reversible draft does not require guessing clipped
            # old nicknames. Validate the new roster before any confirmation.
            x,y=cells[0]
            for attempt in range(3):
                self.device.click(x+44,y+37)
                image=self.screen('lodge-draft.png')
                if len(self.left_cells(image))<len(cells):break
            else:raise Assistance('猫窝草稿移除点击三次未生效，尚未提交')
        if self.left_cells(image): raise Assistance('未能清空猫窝待确认名单，尚未提交')
        remaining={self.cats[key]['nickname']:key for key in desired}
        if len(remaining)!=len(desired) or any(sum(c['nickname']==name for c in self.cats.values())!=1 for name in remaining):
            raise Assistance('猫窝目标昵称有重复，尚未提交；需要核对候选实例')
        previous=None
        for attempt in range(20):
            image=self.screen(f'lodge-top-{attempt}.png')
            panel=image[180:518,532:1080]
            if previous is not None and float(cv2.absdiff(previous,panel).mean())<1:break
            previous=panel.copy()
            if not self.scroll_lodge(image,False):break
        else:raise Assistance('猫窝候选未能回到顶部，尚未提交')
        for page in range(24):
            self.run.check();image=self.screen(f'lodge-search-{page}.png')
            hits={}
            for item in self.words(image,(532,180,515,340)):
                x,y,w,h=item['box']
                if y<190 or y+h>518:continue
                reading=self.recognizer.ocr.consensus(image,(max(532,int(x)-4),int(y)-3,int(w)+8,int(h)+6))
                name=reading['value'].replace(' ','')
                if reading['consistent'] and name in remaining:
                    if name in hits:raise Assistance('猫窝候选重复，尚未提交：'+name)
                    hits[name]=item['box']
            for name,(x,y,w,h) in hits.items():
                before=len(self.left_cells(image))
                for attempt in range(3):
                    self.device.click(int(x+w/2),int(y-50))
                    image=self.screen(f'lodge-add-{remaining[name]}-{attempt}.png')
                    count=len(self.left_cells(image))
                    if count==before+1:break
                    if count!=before:raise Assistance('猫窝草稿人数发生意外变化，尚未提交')
                else:raise Assistance('猫窝选择点击三次未生效：'+name)
                remaining.pop(name)
            if not remaining:break
            if not self.scroll_lodge(image,True):break
        if remaining:raise Assistance('未找到猫窝目标：'+'、'.join(remaining)+'；尚未确认猫窝变更')
        image=self.screen('lodge-before-confirm.png')
        expected={self.cats[k]['nickname'] for k in desired}
        if {r['text'].replace(' ','') for r in self.left_names(image)}!=expected:
            raise Assistance('猫窝待确认名单与目标不一致，尚未提交')
        self.run.check();self.click_text(image,'确认',(944,531,138,49))
        self.run.log('猫窝已提交；重新打开管理页验证')
        time.sleep(1.5)
        image=self.screen('lodge-after-confirm.png')
        outer=''.join(x['text'] for x in self.words(image,(900,550,165,63)))
        if '批量管理' not in outer:
            # Confirmation updates the roster but can leave this editor open.
            if self.verified_lodge_names(image)!=expected:
                raise Assistance('提交后页面未知，禁止再次提交猫窝名单')
            self.device.click(1050,151)
            image=self.screen('lodge-close-after-submit.png')
        self.click_text(image,'批量管理',(900,550,165,63))
        image=self.screen('lodge-verified.png')
        if self.verified_lodge_names(image)!=expected:
            raise Assistance('猫窝提交后成员未能读回一致，请检查截图')
        self.device.click(1050,151);self.device.click(1023,135)

    def skill(self,key):
        self.select(key);self.device.click(54,249)
        image=self.screen(key+'-skill.png')
        result=self.recognizer.ocr.consensus(image,(851,194,69,41))
        match=re.fullmatch(r'LV\.?([123])',result['value'].replace(' ','').upper())
        if not result['consistent'] or not match: raise Assistance('无法可靠读取技能等级：'+key)
        self.facts[key]['skill_level']=int(match[1]);self.device.click(42,30)

    def prepare_feed(self):
        # Quick sync deliberately has no detail image for unchanged cats.
        # Read only actual material candidates and possible target skills below.
        # Lock synchronization can change state after the scan. Refresh only
        # eligible material candidates before presenting the batch preview.
        positions={r['instance_id']:(r['page'],r['slot']) for r in self.stage['cats']}
        eligible=[key for key,cat in self.cats.items()
                  if key not in self.run.ctx.get('material_protected',self.run.ctx['protected']) and key not in self.run.ctx['targets']
                  and cat['grade'] in self.run.config['material_grades']]
        # Check candidates in visible page order, not stable-ID order; IDs no
        # longer encode positions after sorting, training, or adding cats.
        for index,key in enumerate(sorted(eligible,key=lambda k:positions.get(k,(len(positions),0))),1):
            if index==1 or index%5==0:
                self.run.log(f'核对陪玩素材锁定状态 {index}/{len(eligible)}')
            if not {'level','locked'}.issubset(self.facts.get(key,{})):
                self.select(key)
        all_targets=self.run.ctx['targets']
        protected=set(self.run.ctx.get('material_protected',self.run.ctx['protected']))|set(all_targets)
        materials=[c for key,c in self.cats.items() if key not in protected
                   and c['grade'] in self.run.config['material_grades'] and not self.facts[key]['locked']]
        possible=[key for key in all_targets if any(
            not self.run.config['same_species_only'] or c['cat_id']==self.cats[key]['cat_id']
            for c in materials)]
        for index,key in enumerate(possible,1):
            self.run.log(f'读取可陪玩目标 {index}/{len(possible)}：{key}')
            self.skill(key)
        plan=feeding_plan(list(self.cats.values()),possible,self.run.ctx['selected'],
                          protected,self.facts,self.run.config)
        preview=dict(plan=plan,signature=self.run.ctx['signature'],facts=self.facts,device=self.device.serial,
                     names={k:c['nickname'] for k,c in self.cats.items()})
        safe_write_json(self.run.directory/'feed-preview.json',preview)
        if not plan: self.run.log('没有符合设置的陪玩素材')
        self.run.journal['feed_preview']=plan
        self.run.journal['feed_names']=preview['names']
        return preview

    def feed(self):
        if not self.run.preview:
            preview=self.prepare_feed()
            if not preview['plan']:return
            self.run.preview=preview
        approved=self.run.preview
        if approved['device']!=self.device.serial or approved['signature']!=self.run.ctx['signature']:
            raise Assistance('陪玩候选、设备或库存与确认时不同，请重新预览')
        targets=[entry['target'] for entry in approved['plan']]
        if len(targets)!=len(set(targets)) or any(k not in self.run.ctx['targets'] for k in targets):
            raise Assistance('陪玩目标不在当前培养范围')
        protected=set(self.run.ctx.get('material_protected',self.run.ctx['protected']))|set(self.run.ctx['targets'])
        plan=feeding_plan(list(self.cats.values()),targets,self.run.ctx['selected'],
                          protected,approved['facts'],self.run.config)
        if plan!=approved['plan']:
            raise Assistance('确认的陪玩名单与当前保护规则不符')
        # The batch already has live preview evidence. Re-read each actual
        # target and material immediately before consumption, rather than
        # repeating a full inventory pass just to confirm the same batch.
        self.run.log('按保存的设置自动执行批次；每次提交前核对目标、素材和锁定状态')
        for entry in plan:
            for material in entry['materials']:
                if material not in self.cats:continue
                self.skill(entry['target'])
                fact=self.facts[entry['target']]
                if fact['level']>=30 and (fact['skill_level']>=3 or not self.run.config['skill_after_max']):break
                if fact['level']>=30 and self.cats[material]['cat_id']!=self.cats[entry['target']]['cat_id']:continue
                try:
                    self.feed_one(entry['target'],material)
                except FeedMaterialUnavailable as error:
                    self.run.journal.setdefault('skipped_materials',[]).append(dict(id=material,reason=str(error)))
                    self.run.log(material+'：跳过素材，'+str(error))
                    self.nav._enter_cattery()

    def feed_one(self,key,material):
        self.step(key, '核对陪玩目标与素材 ' + material)
        self.run.check()
        approved=self.run.preview
        if (not approved or approved.get('device')!=self.device.serial
                or approved.get('signature')!=self.run.ctx['signature']
                or not any(p['target']==key and material in p['materials'] for p in approved.get('plan',[]))):
            raise Assistance('此素材不在已确认批次中，禁止消耗')
        if self.cats[material]['grade'] not in self.run.config['material_grades']:
            raise Assistance('素材评级不符合设置，禁止消耗')
        if self.run.config['same_species_only'] and self.cats[key]['cat_id']!=self.cats[material]['cat_id']:
            raise Assistance('素材不符合仅同种设置，禁止消耗')
        self.select(material)
        if self.facts[material]['locked'] or material in self.run.ctx.get('material_protected',self.run.ctx['protected']) or material in self.run.ctx['targets']:
            raise Assistance('陪玩前发现素材受保护，停止：'+material)
        self.select(key);self.device.click(54,249)
        def read_prior(frame):
            if self.recognizer.page(frame) == 'feed':
                return feed_state(self.recognizer.ocr, frame)
            return None
        _, prior = self.wait_for_value(f'{key}-{material}-feed-before.png', read_prior, '进入目标猫陪玩页')
        self.device.click(790,454)
        image=self.screen(material+'-feed-picker.png')
        name=self.cats[material]['nickname']
        if sum(c['nickname']==name for c in self.cats.values())!=1:raise Assistance('素材昵称不唯一，不能消耗')
        self.select_feed_material(material,name)
        image=self.screen(material+'-feed-selected.png')
        counter=self.recognizer.ocr.consensus(image,(1057,598,42,28))
        selected=self.recognizer.ocr.consensus(image,(144,177,290,33))
        if not counter['consistent'] or counter['value'].replace(' ','')!='1/10' or not selected['consistent'] or selected['value'].replace(' ','')!=name:
            raise Assistance('陪玩素材名称或已选数量未核对一致，尚未提交')
        self.click_text(image,'确认',(1125,590,124,48))
        image=self.screen(key+'-'+material+'-feed-summary.png')
        namecheck=self.recognizer.ocr.nickname(image)
        if not namecheck['consistent'] or namecheck['value']!=self.cats[key]['nickname']:
            raise Assistance('陪玩目标昵称不一致，尚未提交')
        # Exactly one colored material avatar; all other draft slots empty.
        occupied=[]
        for row in range(2):
            for col in range(5):
                x,y=748+104*col,417+95*row
                mask=cv2.cvtColor(image[y:y+77,x:x+79],cv2.COLOR_BGR2HSV)[:,:,1]>90
                if float(mask.mean())>.1:occupied.append((row,col))
        if occupied!=[(0,0)]:raise Assistance('陪玩草稿并非仅一只素材，尚未提交')
        expected=feed_state(self.recognizer.ocr,image,True)
        if (expected['level'],expected['experience'])<=(prior['level'],prior['experience']) and (expected['skill'],expected['skill_exp'])<=(prior['skill'],prior['skill_exp']):
            raise Assistance('陪玩未显示有效收益，尚未提交')
        cost=number(self.recognizer.ocr,image,(1060,620,53,41),'陪玩费用')
        balance=number(self.recognizer.ocr,image,(1154,13,114,43),'金币余额')
        if not 0<cost<=balance:raise Assistance('陪玩费用异常')
        self.run.check()
        action=task_actions.submit(self.device.serial,key,'feed',dict(material=material,before=prior,expected=expected,
                balance=balance,cost=cost,evidence=self.run.run_id+'/'+key+'-'+material+'-feed-summary.png'))
        self.step(key, '陪玩已记录提交，等待读回')
        self.click_text(image,'确认',(1116,620,124,48))
        image=self.confirm_feed_rarity(f'{key}-{material}',prior,expected)
        def read_feed(frame):
            if self.recognizer.page(frame) != 'feed' or feed_confirmation(self.recognizer.ocr, frame):
                return None
            actual = feed_state(self.recognizer.ocr, frame)
            name = self.recognizer.ocr.nickname(frame)
            if (actual == expected and name['consistent'] and name['value'] == self.cats[key]['nickname'] and
                    number(self.recognizer.ocr, frame, (1154,13,114,43), '陪玩后金币余额') == balance - cost):
                return actual
            return None
        _, actual = self.wait_for_value(f'{key}-{material}-feed-readback.png', read_feed,
                                        '陪玩已提交，等待读回经验、技能和金币', first=image)
        self.device.click(42,30);self.nav._enter_cattery()
        count=self.recognizer.ocr.consensus(self.screen(key+'-'+material+'-feed-count.png'),(710,550,120,44))
        match=re.fullmatch(r'(\d+)/(\d+)',count['value'].replace(' ',''))
        if not count['consistent'] or not match or int(match[1])!=len(self.cats)-1:
            raise Assistance('陪玩后库存数量未减少一只，保留待确认记录')
        self.finish_feed(key,material,action,actual)
        self.refresh_feed_growth(key,actual)
        self.run.log('已移除素材，后续按需定位目标，不再逐次重建整仓索引')

    def select_feed_material(self,material,name):
        # Ellipsized card labels only nominate reversible candidates. The full
        # information-panel nickname and exactly one selection authorize use.
        previous=None
        for _ in range(20):
            self.run.check();image=self.screen(material+'-feed-search.png')
            if previous is not None and float(cv2.absdiff(previous[135:548,725:1242],image[135:548,725:1242]).mean())<1:
                break
            hits=[]
            for hit in self.words(image,(722,130,522,420)):
                label=hit['text'].replace(' ','')
                prefix=re.split(r'[.·…]+',label)[0]
                truncated=prefix!=label and len(prefix)>=4 and name.startswith(prefix)
                # Ellipsis depresses OCR confidence (observed .85-.89). This
                # only nominates a reversible click: the full nickname and
                # selection count below still authorize the material.
                if (hit.get('score',0)>=.9 and label==name) or (hit.get('score',0)>=.8 and truncated):
                    hits.append(hit)
            repositioned=False
            for hit in hits:
                x,y,w,h=hit['box']
                # A visible label may belong to an avatar hidden under the
                # header. Bring the whole card into view before clicking.
                if y<210 or y+h>540:
                    self.device.swipe(1180,250 if y<210 else 490,1180,400 if y<210 else 340)
                    repositioned=True;break
                point=(int(x+w/2),int(y-50))
                self.device.click(*point)
                selected=self.screen(material+'-feed-candidate.png')
                if feed_material_busy(self.recognizer.ocr,selected):
                    self.click_text(selected,'取消',(445,425,140,60))
                    cancelled=self.screen(material+'-feed-busy-cancelled.png')
                    empty=self.recognizer.ocr.consensus(cancelled,(1057,598,42,28))
                    if not empty['consistent'] or empty['value'].replace(' ','')!='0/10':
                        raise Assistance('取消游戏编队素材后选择状态不明，未提交消耗')
                    self.click_text(cancelled,'取消',(714,590,126,48))
                    raise FeedMaterialUnavailable('仍在游戏编队中，已取消选择并保留')
                count=self.recognizer.ocr.consensus(selected,(1057,598,42,28))
                full=self.recognizer.ocr.consensus(selected,(144,177,290,33))
                if not count['consistent'] or count['value'].replace(' ','')!='1/10':
                    raise Assistance('陪玩候选选择数量不明，未提交消耗')
                if full['consistent'] and full['value'].replace(' ','')==name:return
                self.device.click(*point)
                cleared=self.screen(material+'-feed-candidate-cleared.png')
                count=self.recognizer.ocr.consensus(cleared,(1057,598,42,28))
                if not count['consistent'] or count['value'].replace(' ','')!='0/10':
                    raise Assistance('非目标陪玩候选未能取消，未提交消耗')
            if repositioned:
                previous=None
                continue
            previous=image
            self.device.swipe(1180,514,1180,215)
        raise Assistance('陪玩选择页未找到已确认素材：'+name)

    def confirm_feed_rarity(self,key,prior,expected):
        image, kind = self.feed_transition(key+'-feed-after-submit.png', expected)
        seen=set()
        for _ in range(3):
            if not kind:return image
            if kind in seen:raise Assistance('陪玩确认框重复出现，保留待确认事务')
            if kind=='max_level' and not (prior['level']==30
                    and self.run.config['skill_after_max']
                    and (expected['skill'],expected['skill_exp'])>(prior['skill'],prior['skill_exp'])):
                raise Assistance('满级陪玩没有已验证的技能收益，禁止确认')
            seen.add(kind);self.run.check()
            self.click_text(image,'确认',(725,429,121,49))
            image, kind = self.feed_transition(key+'-feed-after-'+kind+'.png', expected, previous=kind)
        raise Assistance('陪玩确认步骤过多，保留待确认事务')

    def feed_transition(self, name, expected, previous=None):
        def read(frame):
            kind = feed_confirmation(self.recognizer.ocr, frame)
            if kind:
                return kind if kind != previous else None
            if self.recognizer.page(frame) == 'feed' and feed_state(self.recognizer.ocr, frame) == expected:
                return ''
            return None
        return self.wait_for_value(name, read, '陪玩已提交，等待已知确认框或最终结果')

    def recover_pending_feed(self,action):
        image=self.screen('feed-pending-before.png')
        confirmation=feed_confirmation(self.recognizer.ocr,image)
        if confirmation is None and self.recognizer.page(image)!='feed':return False
        key=action['cat'];details=action['details']
        if key not in self.cats or details['material'] not in self.cats:return False
        if confirmation is None:
            # Resume a submitted feed only with exact independent readback.
            # Recompute old expectations from immutable preview pixels, since
            # an older parser may have misread a cross-level experience value.
            try:
                summary=cv2.imread(str(RUNS/details['evidence']))
                if summary is None:return False
                expected=feed_state(self.recognizer.ocr,summary,True)
                actual=feed_state(self.recognizer.ocr,image)
                balance=number(self.recognizer.ocr,image,(1154,13,114,43),'待确认陪玩金币')
                name=self.recognizer.ocr.nickname(image)
                same_target=name['consistent'] and name['value']==self.cats[key]['nickname']
                matches=(same_target and actual==expected and balance==details['balance']-details['cost'])
            except (ValueError,cv2.error):
                return False
            if matches:
                self.device.click(42,30);self.nav._enter_cattery()
                count=self.recognizer.ocr.consensus(self.screen(key+'-'+details['material']+'-feed-count.png'),(710,550,120,44))
                match=re.fullmatch(r'(\d+)/(\d+)',count['value'].replace(' ',''))
                if not count['consistent'] or not match or int(match[1])!=len(self.cats)-1:return False
                self.facts.setdefault(key,{})
                self.finish_feed(key,details['material'],action['id'],actual)
                if self.run.preview:
                    self.run.preview['plan']=[dict(e,materials=[m for m in e['materials'] if m in self.cats]) for e in self.run.preview['plan']]
                    self.run.preview['plan']=[e for e in self.run.preview['plan'] if e['materials']]
                self.refresh_feed_growth(key,actual)
                self.run.log('上次陪玩已成功，已核对经验、技能、金币和数量并补齐本地删除；不会再次提交')
                return True
            if not same_target or actual != details['before'] or balance != details['balance']:
                return False
        # Known unconfirmed dialog: cancel, then independently prove the game
        # and local inventory still have the exact pre-submission state.
        if confirmation:self.click_text(image,'取消',(445,425,140,60))
        self.device.click(42,30);self.nav._enter_cattery()
        image=self.screen('feed-pending-cancelled-count.png')
        name=self.recognizer.ocr.nickname(image)
        count=self.recognizer.ocr.consensus(image,(710,550,120,44))
        match=re.fullmatch(r'(\d+)/(\d+)',count['value'].replace(' ',''))
        if (not name['consistent'] or name['value']!=self.cats[key]['nickname']
                or not count['consistent'] or not match or int(match[1])!=len(self.cats)):
            return False
        self.device.click(54,249)
        image=self.screen('feed-pending-cancelled-state.png')
        for row in range(2):
            for col in range(5):
                x,y=748+104*col,417+95*row
                hsv=cv2.cvtColor(image[y:y+70,x:x+80],cv2.COLOR_BGR2HSV)
                if float((hsv[:,:,1]>70).mean())>.07:
                    self.device.click(x+40,y+35)
                    image=self.screen('feed-pending-draft-cleared.png')
        if number(self.recognizer.ocr,image,(1060,620,53,41),'取消后陪玩费用')!=0:return False
        actual=feed_state(self.recognizer.ocr,image)
        balance=number(self.recognizer.ocr,image,(1154,13,114,43),'取消陪玩后金币')
        if actual!=details['before'] or balance!=details['balance']:return False
        task_actions.no_effect(action['id'],'已取消未确认陪玩；目标经验、技能、金币和库存数量均与提交前相同：'+self.run.run_id)
        self.run.log('已自动取消上次未确认陪玩并验证无消耗，可安全继续')
        self.device.click(42,30)
        return True

    def refresh_feed_growth(self,key,actual):
        if not self.cats[key]['fixed']:return
        from types import SimpleNamespace
        from .device import FIXED
        from .scan_training import capture_fixed
        from .verification import record_digest
        from .portrait import candidates
        row=next(r for r in self.stage['cats'] if r['instance_id']==key)
        # Old level evidence must not silently re-approve an outdated growth set.
        row['current_evidence']=dict(verified=False,ids=[],images={},error='陪玩升级后等待读取固定成长天赋')
        row['verification']['digest']=record_digest(row);self.publish_stage()
        image=self.screen(key+'-feed-growth.png')
        name=self.recognizer.ocr.nickname(image);portrait=candidates(image)
        if (self.recognizer.page(image)!='cattery' or not name['consistent'] or name['value']!=self.cats[key]['nickname']
                or len(portrait)<2 or portrait[0]['value']!=self.cats[key]['cat_id'] or portrait[0]['inliers']<20
                or portrait[0]['inliers']-portrait[1]['inliers']<10):
            raise Assistance('固定猫陪玩后身份未能读回，先保留已完成消耗，禁止重复提交')
        relative='feed-updates/'+datetime.now().strftime('%Y%m%d-%H%M%S-%f')+'-'+key+'.png'
        root=RUNS/self.stage['run_id'];save_image(root/relative,image)
        temporary=dict(row,detail_image=relative)
        capture_fixed(SimpleNamespace(recognizer=self.recognizer,run_dir=root),temporary,image,FIXED)
        proof=temporary['current_evidence']
        if not proof['verified'] or proof['level']!=actual['level']:
            raise Assistance('陪玩后的固定成长等级未能核对一致，等待补读')
        row['current_evidence']=proof;row['verification']['digest']=record_digest(row)
        self.publish_stage()

    def finish_feed(self,key,material,action,actual):
        self.run.check()
        rows = read_csv(INVENTORY)
        remaining = [row for row in rows if row['instance_id'] != material]
        if len(remaining) != len(rows) - 1 or key == material:
            raise Assistance('素材本地实例已变化')
        image = f'{self.run.run_id}/{key}-{material}-feed-count.png'
        proof = dict(scan_id=self.stage['run_id'], before=inventory_fingerprint(rows),
                     after=inventory_fingerprint(remaining), actual=actual, image=image,
                     sha256=hashlib.sha256((RUNS / image).read_bytes()).hexdigest())
        entry = task_actions.record_feed_readback(action, self.device.serial, key, material, proof)
        self.finish_verified_feed(entry)

    def finish_verified_feed(self, entry):
        """Finish a previously verified deletion without a second game action."""
        self.run.check()
        key, material = entry['cat'], entry['details']['material']
        proof = entry['details']['local_commit']
        evidence = (RUNS / proof['image']).resolve()
        if (entry['kind'] != 'feed' or entry['device'] != self.device.serial or
                proof['scan_id'] != self.stage['run_id'] or key == material or
                not evidence.is_relative_to(RUNS.resolve()) or not evidence.is_file() or
                hashlib.sha256(evidence.read_bytes()).hexdigest() != proof['sha256']):
            raise Assistance('上次陪玩读回证据已变化，暂停补齐本地库存')
        rows = read_csv(INVENTORY)
        ids = {row['instance_id'] for row in rows}
        remaining = [row for row in rows if row['instance_id'] != material]
        fingerprint = inventory_fingerprint(rows)
        stage_ids = {row.get('instance_id') for row in self.stage['cats']}
        if (key not in ids or ids != set(self.cats) or len(ids) != len(rows) or
                len(stage_ids) != len(self.stage['cats']) or
                stage_ids not in (ids | {material}, ids - {material}) or
                fingerprint not in (proof['before'], proof['after']) or
                inventory_fingerprint(remaining) != proof['after']):
            raise Assistance('陪玩后本地库存或扫描证据已变化，暂停补齐')
        if fingerprint == proof['before']:
            save_inventory(remaining)
        from .task_runtime import signature
        self.run.ctx['signature']=signature()
        if self.run.preview:self.run.preview['signature']=self.run.ctx['signature']
        self.cats.pop(material,None);self.facts.pop(material,None)
        actual = proof['actual']
        self.facts.setdefault(key,{}).update(level=actual['level'],skill_level=actual['skill'])
        self.run.ctx['cats']=[c for c in self.run.ctx['cats'] if c['id']!=material]
        self.stage['cats']=[c for c in self.stage['cats'] if c['instance_id']!=material]
        if self.cats[key].get('fixed'):
            from .verification import record_digest
            row = next(row for row in self.stage['cats'] if row['instance_id'] == key)
            if row.get('current_evidence', {}).get('level') != actual['level']:
                row['current_evidence'] = dict(verified=False, ids=[], images={}, error='陪玩后固定成长天赋等待读回')
                row['verification']['digest'] = record_digest(row)
        self.stage['expected_count']=len(self.cats)
        self.stage['positions_stale']=True
        self.stage['rename_plan']=dict(status='needs_assistance',error='陪玩后正在刷新列表定位',items=[])
        self.publish_stage();self.inventory_moved=True;self.nav.current_page=None
        task_actions.verified(entry['id'], proof['image'])
        self.run.log(key+'：陪玩已验证，仅移除 '+material+'，等级 '+str(actual['level'])+'，技能 '+str(actual['skill']))

    def talent(self):
        for key in self.run.ctx['targets']:
            if self.cats[key]['fixed']: continue
            self.step(key, '进入天赋页并读取五槽')
            self.select(key);self.device.click(53,350)
            self.train_one(key)
            self.device.click(42,30)

    def recover_pending_training(self, action):
        from .portrait import require_known

        key, kind, details = action['cat'], action['kind'], action['details']
        if key not in self.cats or details.get('scan_id', self.stage['run_id']) != self.stage['run_id']:
            return False
        cat = self.cats[key]
        if sum(c['nickname'] == cat['nickname'] and c['cat_id'] == cat['cat_id'] for c in self.cats.values()) != 1:
            return False

        def target_is_visible(image):
            if self.recognizer.page(image) != 'talents':
                return False
            dialog = ''.join(word['text'] for word in self.words(image, (330, 90, 560, 260)))
            if any(title in dialog for title in ('天赋重置', '天赋选择', '是否确定重置天赋')):
                return False
            name = self.recognizer.ocr.nickname(image)
            return name['consistent'] and name['value'] == cat['nickname'] and require_known(image) == cat['cat_id']

        image = self.screen(key + '-pending-training.png')
        try:
            if not target_is_visible(image):
                return False
            level = self.recognizer.ocr.level(image)
            match = re.fullmatch(r'LV\.(\d+)', level['value'])
            if not level['consistent'] or not match:
                return False
            current, points = self.current_talents(key)
            final = self.screen(key + '-pending-training-final.png')
            if not target_is_visible(final):
                return False
            if kind == 'reset':
                balance = number(self.recognizer.ocr, final, (1160,15,105,39), '待确认重置的金币')
                success = (set(current) == set(cat['initial']) and points == int(match[1]) // 5
                           and balance == details['balance'] - details['cost'])
                unchanged = (balance == details['balance'] and details.get('before') is not None
                             and set(current) == set(details['before']) and points == details.get('points'))
            else:
                success = set(current) == set(details['after']) and points == details['points'] - 1
                unchanged = set(current) == set(details['before']) and points == details['points']
        except (Assistance, ValueError, KeyError, cv2.error):
            return False
        if not (success or unchanged):
            return False
        self.save_current_evidence(key, current)
        evidence = f'{self.run.run_id}/{key}-pending-training-final.png'
        if success:
            task_actions.verified(action['id'], evidence)
            self.sync_training_readback(key, self.run.ctx['routes'][key], current)
            self.run.log(key + '：上次培养已生效，已通过读回补齐记录')
        else:
            task_actions.no_effect(action['id'], '已核对培养前的天赋、点数与适用的金币：' + evidence)
            self.run.log(key + '：上次培养未生效，本轮暂停')
        return True

    def current_talents(self,key):
        self.wait_for_value(key+'-talent-entry.png',
                            lambda image: True if self.recognizer.page(image)=='talents' else None,
                            '确认天赋页已打开')
        for _ in range(2):self.device.swipe(1010,215,1010,535,400)
        seen=set();empty=0
        def read_talents(frame):
            if self.recognizer.page(frame) == 'talents':
                return page_talents(self.recognizer,frame), empty_slots(self.recognizer,frame)
            return None
        for position in ('top','bottom','bottom-retry1','bottom-retry2'):
            name = key + '-current-' + position + '.png'
            image,(found,slots)=self.wait_for_value(name,read_talents,'读取当前天赋页')
            if position == 'top':
                save_image(self.run.directory / name, image)
            seen.update(found)
            empty=max(empty,slots)
            valid=len(chains(seen,self.recognizer.talents))==len(seen) and len(seen)+empty==5
            if position!='top' and valid:break
            if position!='bottom-retry2':self.device.swipe(1010,515,1010,205,650)
        # Transaction journals always reference the final bottom observation.
        save_image(self.run.directory/(key+'-current-bottom.png'),image)
        if len(chains(seen,self.recognizer.talents))!=len(seen) or len(seen)+empty!=5:
            raise Assistance('未能完整读齐五个天赋槽（含空槽），暂停以避免误覆盖')
        points=0 if self.cats[key]['fixed'] else number(self.recognizer.ocr,image,(1056,607,44,40),'剩余天赋点',6)
        self.facts.setdefault(key,{}).update(current_talent_ids=sorted(seen),points=points,
            graduated=graduated(seen,self.run.ctx['routes'][key],self.recognizer.talents))
        safe_write_json(self.run.directory/'observed-cats.json',self.facts)
        return sorted(seen),points

    def offered_talents(self,key):
        image=self.screen(key+'-before-choice.png')
        self.click_text(image,'使用天赋点',(1100,607,148,45))
        offers=[]
        def read_offer(image):
            header=self.recognizer.ocr.consensus(image,(366,151,124,41))
            if header['consistent'] and header['value']=='天赋选择':
                return talent_id(self.recognizer.ocr,image,(515,269,234,30),self.recognizer.talents)
            return None
        for index,x in enumerate((446,576,705,834)):
            self.run.check();self.device.click(x,424,pause=.35)
            _,offer=self.wait_for_value(key+f'-choice-{index}.png',read_offer,'读取四选一天赋')
            offers.append(offer)
        if len(offers)!=4:raise Assistance('天赋候选未读齐')
        return offers

    def mark_training_changed(self,key):
        """Invalidate old rename evidence before an irreversible talent click."""
        from .verification import record_digest
        row=next(r for r in self.stage['cats'] if r['instance_id']==key)
        row['current_evidence'].update(verified=False,error='天赋操作后等待读回验证')
        row['verification']['digest']=record_digest(row)
        self.stage['rename_plan']=dict(status='needs_assistance',error='培养状态已变化，完成后重新生成统一改名预览',items=[])
        self.publish_stage()

    def publish_stage(self):
        safe_write_json(RUNS/self.stage['run_id']/'scan.json',self.stage)
        with self.run.state.lock:self.run.state.stage=self.stage

    def save_current_evidence(self,key,current):
        from .verification import record_digest
        row=next(r for r in self.stage['cats'] if r['instance_id']==key)
        folder='task-updates/'+datetime.now().strftime('%Y%m%d-%H%M%S-%f')
        directory=RUNS/self.stage['run_id']/folder;directory.mkdir(parents=True,exist_ok=True)
        images={}
        for position in ('top','bottom'):
            name=key+'-current-'+position+'.png'
            target=directory/name;shutil.copy2(self.run.directory/name,target)
            images[folder+'/'+name]=hashlib.sha256(target.read_bytes()).hexdigest()
        row['current_evidence']=dict(ids=sorted(current),verified=True,images=images,
            source='verified_task_readback',error='',empty_slots=5-len(chains(current,self.recognizer.talents)))
        row['verification']['digest']=record_digest(row)
        self.publish_stage()

    def reset_one(self,key):
        self.step(key, '核对洗天赋费用与二次确认')
        if not self.run.config['reset_enabled']:
            self.run.log(key+'：未开启重置，保留当前培养状态');return False
        if task_actions.reset_today(self.device.serial,key):
            self.run.log(key+'：今天已经重置过，跳过');return False
        image=self.screen(key+'-before-reset.png')
        bottom=''.join(x['text'] for x in self.words(image,(736,597,255,55)))
        if re.search(r'\d+[:：]\d+',bottom):
            self.run.log(key+'：重置倒计时中，跳过');return False
        if '重置天赋' not in bottom:
            self.run.log(key+'：没有可用重置入口，跳过');return False
        self.click_text(image,'重置天赋',(780,600,133,55))
        image=self.screen(key+'-reset-dialog.png')
        header=''.join(x['text'] for x in self.words(image,(350,95,290,65)))
        if '天赋重置' not in header:raise Assistance('重置弹窗未确认，未消耗金币')
        cost=reset_cost(self.recognizer.ocr,image)
        approval=getattr(self.run,'reset_approval',None)
        if isinstance(approval,dict) and (key!=approval['target'] or cost>approval['max_cost']):
            self.device.click(496,580)
            raise Assistance('重置超出本次单猫批准额度，未提交')
        balance=number(self.recognizer.ocr,image,(1160,15,105,39),'金币余额')
        if not may_reset(balance,cost,self.run.config['min_coins'],True):
            self.device.click(496,580)
            self.run.log(f'金币下限：{balance} - {cost} < {self.run.config["min_coins"]}，停止后续重置')
            self.reset_budget_exhausted=True;return False
        self.run.check()
        self.click_text(image,'确认',(740,551,130,57))
        def reset_confirmed(frame):
            question=self.recognizer.ocr.consensus(frame,(565,313,190,36))
            if question['consistent'] and question['value'].replace('？','?')=='是否确定重置天赋?':
                return True
            return None
        image,_=self.wait_for_value(key+'-reset-final-confirm.png',reset_confirmed,
                                    '等候重置的第二次确认弹窗，尚未提交扣款')
        final_balance=number(self.recognizer.ocr,image,(1160,15,105,39),'确认前金币')
        if final_balance!=balance or not may_reset(final_balance,cost,self.run.config['min_coins'],True):
            raise Assistance('最终确认前金币变化，未提交重置')
        self.run.check()
        if image is not None:
            save_image(self.run.directory / (key + '-reset-final-confirm.png'), image)
        action=task_actions.submit(self.device.serial,key,'reset',dict(balance=balance,cost=cost,
                     floor=self.run.config['min_coins'],before=self.facts[key].get('current_talent_ids'),
                     points=self.facts[key].get('points'),scan_id=self.stage['run_id'],
                     evidence=self.run.run_id+'/'+key+'-reset-final-confirm.png',
                    preview_evidence=self.run.run_id+'/'+key+'-reset-dialog.png'))
        self.step(key, '洗天赋已记录提交，等待读回')
        self.mark_training_changed(key)
        self.click_text(image,'确认',(726,430,120,45))
        def read_balance(frame):
            value=number(self.recognizer.ocr,frame,(1160,15,105,39),'重置后金币')
            return value if value == balance-cost else None
        image,after_balance=self.wait_for_value(key+'-reset-after.png',read_balance,'重置已提交，核对扣款')
        current,points=self.current_talents(key)
        if set(current)!=set(self.cats[key]['initial']) or after_balance!=balance-cost or points!=self.facts[key]['level']//5:
            raise Assistance('重置已提交，但天赋、点数或金币读回不一致；禁止再次提交，请检查截图')
        self.save_current_evidence(key,current)
        if image is not None:
            save_image(self.run.directory / (key + '-reset-after.png'), image)
        task_actions.verified(action,self.run.run_id+'/'+key+'-reset-after.png')
        self.sync_training_readback(key, self.run.ctx['routes'][key], current)
        self.run.log(f'{key}：重置验证成功，花费 {cost}，余额 {after_balance}')
        return True

    def sync_training_readback(self, key, target, current):
        evidence = self.run.run_id+'/'+key+'-current-bottom.png'
        complete = graduated(current, target, self.recognizer.talents)
        web_sync.after_training(self.cats[key], target, current, complete, evidence, self.stage['run_id'])

    def train_one(self,key):
        target=self.run.ctx['routes'][key]
        previous=graduation_state.previous(self.cats[key])
        if previous.get('completed_target'):
            if set(previous['completed_target'])!=set(target):
                raise Assistance(key+'：已毕业猫的培养目标发生变化，未重置，请先确认新方向')
            self.run.log(key+'：已有实际毕业证据，不再调整天赋');return
        if len(chains(target,self.recognizer.talents))>5:raise Assistance('推荐目标超过五条成长链')
        for _ in range(14): # At most six learns, one reset, six more learns.
            self.run.check();current,points=self.current_talents(key)
            if graduated(current,target,self.recognizer.talents):
                graduation_state.observe(self.cats[key],target,current,True,
                                         self.run.run_id+'/'+key+'-current-bottom.png')
                self.run.log(key+'：实际天赋已毕业，停止洗天赋');return
            if not points:
                if self.facts[key]['level']<30:
                    self.run.log(key+'：暂无天赋点，等待升级');return
                if getattr(self,'reset_budget_exhausted',False) or not self.reset_one(key):return
                continue
            offered=self.offered_talents(key)
            choice=choose_talent(current,offered,target,self.recognizer.talents)
            if not choice:
                self.device.click(454,520)
                if getattr(self,'reset_budget_exhausted',False) or not self.reset_one(key):return
                continue
            index=offered.index(choice['talent_id']);self.device.click((446,576,705,834)[index],424,pause=.35)
            image=self.screen(key+'-learn-plan.png')
            if talent_id(self.recognizer.ocr,image,(515,269,234,30),self.recognizer.talents)!=choice['talent_id']:
                raise Assistance('学习前候选发生变化')
            if choice['replacement']:
                # Opening the replacement chooser does not select a slot.
                # Keep its screenshot for live calibration before confirmation.
                self.click_text(image,'习得',(780,494,115,51))
                self.screen(key+'-replacement-picker.png')
                raise Assistance('已打开天赋覆盖选择页，尚未选择覆盖对象；正在校准并核对目标天赋')
            self.run.check()
            expected=[x for x in current if self.recognizer.talents[x]['family_id']!=self.recognizer.talents[choice['talent_id']]['family_id']]+[choice['talent_id']]
            action=task_actions.submit(self.device.serial,key,'learn',dict(before=current,after=expected,points=points,
                                   scan_id=self.stage['run_id'],
                                  evidence=self.run.run_id+'/'+key+'-learn-plan.png'))
            self.step(key, '习得或提升已记录提交，等待读回')
            label='提升' if any(self.recognizer.talents[x]['family_id']==self.recognizer.talents[choice['talent_id']]['family_id'] for x in current) else '习得'
            self.mark_training_changed(key)
            self.click_text(image,label,(780,494,115,51))
            actual,left=self.current_talents(key)
            if set(actual)!=set(expected) or left!=points-1:
                raise Assistance('学习已提交但天赋或点数未读回一致，请勿重复提交')
            self.save_current_evidence(key,actual)
            task_actions.verified(action,self.run.run_id+'/'+key+'-current-bottom.png')
            self.sync_training_readback(key, target, actual)
            self.run.log(key+'：已学习 '+self.recognizer.talents[choice['talent_id']]['name'])
        raise Assistance('培养操作超过本轮上限，停止检查')

    def graduate(self):
        raise Assistance('毕业改名已合并到扫描结果的统一预览，请确认后执行；不再单独扫描或自动改名')

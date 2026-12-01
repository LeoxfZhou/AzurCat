"""Guarded in-game rename: verify before confirming and after every write."""

from __future__ import annotations

import json
import hashlib
import re
import time
import threading
from datetime import date, datetime

import cv2

from .device import Device, align_cattery_grid, scroll_cattery_to_top, best_text, save_image, restore_grid_position, same_grid_order, swipe_cattery_page
from .portrait import candidates as portrait_candidates
from .device_settings import selected_serial
from .recognition import Recognizer, ROOT, read_csv
from .storage import INVENTORY, RUNTIME, RUNS, safe_write_json, save_inventory
from .nickname_rules import safe_name, fallback_name, remember_rejection

INPUT_PROFILE = 'maa-post-input-text-ime-confirm-v2'


class GridPositionError(RuntimeError):
    """Reversible list navigation failed; no game write was submitted."""


def rename_grid_offset(baseline, current):
    """Use visible avatar interiors; renamed labels and clipped rows vary."""
    candidates = []
    for shift in range(-220, 221):
        differences = [float(cv2.absdiff(baseline[y+12:y+75, x+12:x+75],
                                        current[y+shift+12:y+shift+75, x+12:x+75]).mean())
                       for y in (143, 291, 439) for x in (735, 859, 990, 1118)
                       if 145 <= y+shift+12 and y+shift+75 <= 548]
        if len(differences) >= 8:
            candidates.append((sum(differences) / len(differences), max(differences), shift))
    mean, worst, shift = min(candidates)
    if mean >= 12 or worst >= 20:
        # Idle portrait animation changes sharp interior pixels. The existing
        # same-page verifier checks every avatar plus the complete list strip.
        # Reuse that proof for small offsets; larger jumps remain strict.
        if abs(shift)<=12 and same_grid_order(None,baseline,current):return shift
        raise GridPositionError('可见头像不能确认原列表位置')
    return shift


def restore_rename_grid(device, baseline, recognizer=None):
    for _ in range(4):
        for read_attempt in range(3):
            image = device.screenshot()
            try:
                shift = rename_grid_offset(baseline, image)
                break
            except RuntimeError:
                if recognizer is not None and device.is_google_play_prompt(recognizer,image):
                    device.dismiss_google_play_prompt(recognizer)
                    continue
                if read_attempt == 2:
                    raise
                time.sleep(0.6)
        else:
            raise RuntimeError('通知或页面仍遮挡猫窝，自动恢复三次后停止')
        # The existing grid verifier searches +/-12 px and the hit target is
        # centered within an 88x85 avatar. Match the scanner's 10 px tolerance.
        if abs(shift) <= 10:
            return image
        device.swipe(1180, 400, 1180, 400-shift, duration=850)
    raise GridPositionError('猫列表位置未恢复')


def pilot_is_valid(marker, serial):
    return marker.get('device_serial') == serial and marker.get('input_profile') == INPUT_PROFILE


def duplicate_identity(rows,instance_id):
    """Only complete, distinct current-talent fingerprints disambiguate names."""
    signatures=[]
    for row in rows:
        proof=row.get('current_evidence',{})
        if not proof.get('verified') or not proof.get('ids'):
            raise ValueError('同种同名猫缺少完整当前天赋证据，请先修复扫描')
        signatures.append(tuple(sorted(proof['ids'])))
    target=next((i for i,r in enumerate(rows) if r.get('instance_id')==instance_id),None)
    if target is None or signatures.count(signatures[target])!=1:
        raise ValueError('同种同名猫的当前天赋也相同，无法可靠区分实例；请先人工区分')
    return set(signatures[target])


def update_scan_nickname(stage,plan,reading,image):
    """Keep original initial-talent evidence, attach the verified new name."""
    from .verification import record_digest
    if not reading.get('consistent') or reading['value']!=plan['target']:
        raise ValueError('新昵称尚未读回一致')
    row=next(r for r in stage['cats'] if r.get('instance_id')==plan['id'])
    if row['nickname']['value'] not in (plan['current'],plan['target']):
        raise ValueError('扫描中的昵称已经变化')
    relative='rename-updates/'+datetime.now().strftime('%Y%m%d-%H%M%S-%f')+'-'+plan['id']+'.png'
    path=RUNS/stage['run_id']/relative;save_image(path,image)
    row['nickname']=dict(reading);row['detail_nickname']=dict(reading)
    row['nickname_image']=relative
    row['nickname_proof']=dict(before=plan['current'],after=plan['target'],image=relative,sha256=hashlib.sha256(path.read_bytes()).hexdigest())
    row['verification']['digest']=record_digest(row)
    safe_write_json(RUNS/stage['run_id']/'scan.json',stage)


class Renamer:
    def __init__(self, stage: dict, plans: list[dict], mode: str, on_progress=None, stop_event=None):
        self.stop_event = stop_event or threading.Event()
        self.current_page = None
        if stage.get('positions_stale'):raise ValueError('陪玩后实例位置正在刷新，请等待完成')
        if not stage.get("applied") or stage.get("status") != "complete":
            raise ValueError("请先完成扫描复核并应用库存")
        if stage.get("device_serial") != selected_serial():
            raise ValueError("模拟器端口已变化，请在当前设备重新扫描")
        if mode not in ("pilot", "batch"):
            raise ValueError("改名模式无效")
        marker_path = RUNTIME / "pilot.json"
        if mode == "batch":
            marker = json.loads(marker_path.read_text(encoding="utf-8")) if marker_path.exists() else {}
            if not pilot_is_valid(marker, stage['device_serial']):
                raise ValueError("当前设备和输入方式尚未通过单只猫改名验证")
        self.stage = stage
        self.mode = mode
        self.on_progress = on_progress or (lambda journal: None)
        self.plans = [dict(p, target=p['target'] if p.get('strict_target') else safe_name(p['target'])) for p in (plans[:1] if mode == "pilot" else plans)]
        previous_path = RUNS / stage['run_id'] / 'rename.json'
        history_dir = RUNS / stage['run_id'] / 'rename-attempts'
        histories = list(history_dir.glob('*.json'))
        if previous_path.exists():
            histories.append(previous_path)
        for history in histories:
            previous = json.loads(history.read_text(encoding='utf-8'))
            unresolved = {entry['id'] for entry in previous.get('items', [])
                          if entry.get('status') in ('submitted', 'result_unknown')}
            if unresolved & {plan['id'] for plan in self.plans}:
                raise ValueError('上次改名提交结果待确认，必须先检查游戏实际昵称，不能重复提交')
        inventory = {row["instance_id"]: row for row in read_csv(INVENTORY)}
        if len(inventory) != len(stage["cats"]):
            raise ValueError("本地库存数量已变化，请重新扫描并应用")
        for index, row in enumerate(stage["cats"], start=1):
            instance_id = row.get("instance_id")
            if not instance_id:
                matches = [r for r in inventory.values() if r['cat_id']==row['cat_id']['value'] and r['nickname']==row['nickname']['value'] and
                           sorted(r['initial_talent_ids'].split(' + '))==sorted(t['value'] for t in row['initial_talents'])]
                if len(matches)!=1: raise ValueError('旧扫描无法关联稳定实例 ID，请重新扫描并应用')
                instance_id=matches[0]['instance_id']
                row['instance_id']=instance_id
            local = inventory.get(instance_id)
            original_talents = " + ".join(entry["value"] for entry in row["initial_talents"])
            if not local or local["cat_id"] != row["cat_id"]["value"] or \
                    sorted(local["initial_talent_ids"].split(" + ")) != sorted(original_talents.split(" + ")):
                raise ValueError(f"{instance_id} 的猫种或天赋已变化，请重新扫描并应用")
        if not self.plans:
            raise ValueError("没有待修改的昵称")
        targets = set()
        for plan in self.plans:
            instance_id = plan.get("id", "")
            current = plan.get("current", "")
            target = plan.get("target", "")
            if instance_id not in inventory or inventory[instance_id]["nickname"] != current:
                raise ValueError(f"本地库存已变化：{instance_id}")
            if not target or len(target) > 20 or target in targets or re.search(r"[,\r\n]", target):
                raise ValueError(f"目标昵称不合法或重复：{target}")
            if current == target:
                raise ValueError("待修改昵称与当前昵称相同")
            matching = [row for row in stage["cats"]
                        if row["cat_id"]["value"] == inventory[instance_id]["cat_id"]
                        and row["nickname"]["value"] == current]
            if len(matching) != 1:
                duplicate_identity(matching,instance_id)
            targets.add(target)
        other_names = ({row["nickname"] for row in inventory.values()}
                       - {plan["current"] for plan in self.plans})
        if targets & other_names:
            raise ValueError("目标昵称与未修改猫的当前昵称冲突")
        self.recognizer = Recognizer()
        self.device = Device()
        self.journal_path = RUNS / stage["run_id"] / "rename.json"
        if previous_path.exists() and not histories[:-1]:
            safe_write_json(history_dir / 'legacy.json', json.loads(previous_path.read_text(encoding='utf-8')))
        self.history_path = history_dir / (datetime.now().strftime('%Y%m%d-%H%M%S-%f') + '.json')
        self.journal = {"run_id": stage["run_id"], "mode": mode, "status": "running",
                        'started_at': datetime.now().isoformat(), 'device_serial': self.device.serial,
                        "items": [], "error": ""}
        self._save()

    def _check_stop(self):
        if getattr(self, 'stop_event', None) and self.stop_event.is_set():
            raise RenameStopped('已按请求停止；未开始的猫保持原名')

    def _save(self):
        safe_write_json(self.history_path, self.journal)
        safe_write_json(self.journal_path, self.journal)
        self.on_progress(self.journal)

    def _capture(self, name):
        image = self.device.screenshot()
        save_image(RUNS / self.stage["run_id"] / name, image)
        return image

    def _contains(self, image, roi, text):
        return text in "".join(item.get("text", "") for item in self.recognizer.ocr.read(image, roi))

    def _is_rename_dialog(self, image):
        title = ''.join(item.get('text', '') for item in
                        self.recognizer.ocr.read(image, (480, 265, 310, 45)))
        return (any(label in title for label in ('请录入名称', '请输入名称')) and
                self._contains(image, (445, 425, 140, 60), '取消') and
                self._contains(image, (715, 425, 140, 60), '确认'))

    def _input_overlay_visible(self, image):
        white = (image[616:720].min(axis=2) > 235).mean()
        return white > 0.8 and self._contains(image, (1120, 620, 160, 90), '确定')

    def _enter_cattery(self):
        for _ in range(6):
            image = self._capture("rename-navigation.png")
            from .task_vision import feed_material_busy
            if feed_material_busy(self.recognizer.ocr,image):
                self.device.click(510,453)  # Preserve cats still equipped in game.
                continue
            if self._is_rename_dialog(image):
                self.device.click(510, 453)  # Cancel an unsubmitted leftover dialog.
                continue
            if (self._contains(image,(960,589,155,48),'已选中') and
                    self._contains(image,(714,590,126,48),'取消')):
                self.device.click(774,613)  # Cancel an unsubmitted feed selection.
                continue
            if self.recognizer.page(image) == "cattery":
                return
            if self._contains(image, (350,90,270,80), '天赋重置'):
                self.device.click(882,124)  # Close preview, never its confirmation.
                continue
            choice=self.recognizer.ocr.consensus(image,(366,151,124,41))
            if choice['consistent'] and choice['value']=='天赋选择':
                # Resume can start in a previously inspected, unsubmitted offer.
                self.device.click(454,520)
                continue
            if self.recognizer.page(image) in ("talents", "feed"):
                self.device.click(42, 30, pause=1.5)
                continue
            if self.device.is_cat_rest_reward(self.recognizer, image):
                save_image(RUNS / self.stage["run_id"] / "rename-cat-rest-reward-before.png", image)
                self.device.confirm_cat_rest_reward()
                self._capture("rename-cat-rest-reward-after.png")
                continue
            if self.device.is_google_play_prompt(self.recognizer,image):
                self.device.dismiss_google_play_prompt(self.recognizer)
                continue
            if self._contains(image,(115,146,47,170),'喵窝管理'):
                self.device.click(1050,151)  # Cancel the unsubmitted roster draft.
                continue
            if self._contains(image,(900,550,165,63),'批量管理'):
                self.device.click(1023,135)
                continue
            if self._contains(image, (465, 640, 200, 76), "生活区"):
                self.device.click(562, 678)
            elif self._contains(image, (545, 345, 200, 80), "指挥喵"):
                self.device.click(653, 475)
            else:
                raise RuntimeError("无法识别当前页面，请手动进入猫窝后重试")
        raise RuntimeError("进入猫窝超时")

    def _move_to_page(self, page):
        self._check_stop()
        self._enter_cattery()
        if self.current_page == page:
            baseline = cv2.imread(str(RUNS / self.stage['run_id'] / self.stage.get('position_grid_prefix','') / f'page{page:02d}-grid.png'))
            current = self.device.screenshot()
            if baseline is not None and same_grid_order(self.recognizer, baseline, current):
                return
        # Selecting/renaming a cat can auto-scroll the list. Re-establish the
        # page from the top unless pixels verify the previous page number.
        scroll_cattery_to_top(self.device, self.recognizer)
        for page_index in range(page):
            self._check_stop()
            pages=self.stage.get('pages',[])
            step=pages[page_index+1].get('scroll_step') if page_index+1<len(pages) else None
            swipe_cattery_page(self.device, step)
            baseline = cv2.imread(str(RUNS / self.stage['run_id'] / self.stage.get('position_grid_prefix','') / f'page{page_index + 1:02d}-grid.png'))
            if baseline is None:
                raise RuntimeError('缺少翻页定位截图，停止改名')
            aligned = restore_rename_grid(self.device, baseline, self.recognizer)
            if not same_grid_order(self.recognizer, baseline, aligned):
                raise GridPositionError('翻页后猫窝排列与扫描不同')
        self.current_page = page

    def _verify_position(self, plan):
        matches = [row for row in self.stage['cats'] if row.get('instance_id') == plan['id']]
        if len(matches) != 1:
            raise RuntimeError("稳定实例 ID 未唯一关联本次扫描，请重新扫描")
        row = matches[0]
        self._move_to_page(row["page"])
        baseline = cv2.imread(str(RUNS / self.stage['run_id'] / self.stage.get('position_grid_prefix','') / f"page{row['page']:02d}-grid.png"))
        if baseline is None:
            raise RuntimeError('缺少定位截图，停止改名')
        aligned = restore_rename_grid(self.device, baseline, self.recognizer)
        if not same_grid_order(self.recognizer, baseline, aligned):
            raise GridPositionError('猫窝排列与扫描时不同')
        image = self._capture(f"rename-{plan['id']}-before.png")
        if self.recognizer.page(image) != 'cattery':
            raise RuntimeError('定位时已离开猫窝，停止改名')
        spot = self.recognizer.grid_slot(image, row['slot'])
        # Small permitted grid offsets can confuse the cropped avatar model.
        # The proven grid position only nominates a reversible selection;
        # full portrait + exact nickname below must verify before any write.
        x, y, width, height = spot["bounds"]
        for attempt in range(3):
            self._check_stop()
            if attempt:
                # A click can be swallowed while the scroller is settling.
                # Reconfirm the grid before repeating a reversible selection.
                aligned=restore_rename_grid(self.device,baseline,self.recognizer)
                if not same_grid_order(self.recognizer,baseline,aligned):
                    raise RuntimeError('重新选猫前列表位置变化，停止')
            self.device.click(x + width // 2, y + height // 2, pause=1.2 if attempt else .9)
            detail = self._capture(f"rename-{plan['id']}-selected.png")
            portraits = portrait_candidates(detail)
            species_ok=(len(portraits)>=2 and portraits[0]['value']==row['cat_id']['value']
                        and portraits[0]['inliers']>=20 and portraits[0]['inliers']-portraits[1]['inliers']>=10)
            current = self.recognizer.ocr.nickname(detail)
            if species_ok and current['value']==plan['current'] and current['consistent']:
                break
        else:
            raise RuntimeError(f"{plan['id']} 选猫重试三次后，立绘或完整昵称仍未匹配，停止")
        matching=[r for r in self.stage['cats'] if r['cat_id']['value']==row['cat_id']['value']
                  and r['nickname']['value']==plan['current']]
        if len(matching)>1:
            expected=duplicate_identity(matching,plan['id'])
            self._verify_duplicate_talents(plan,expected)

    def _verify_duplicate_talents(self,plan,expected):
        from .task_vision import page_talents,empty_slots
        from .task_policy import chains
        self.device.click(53,350)
        if self.recognizer.page(self.device.screenshot())!='talents':
            raise RuntimeError('重名猫核对未打开天赋页，停止改名')
        for _ in range(3):self.device.swipe(1010,215,1010,535)
        seen=set();empty=0
        for position in ('top','bottom','bottom-retry1','bottom-retry2'):
            image=self._capture(f"rename-{plan['id']}-identity-{position}.png")
            if self.recognizer.page(image)!='talents':raise RuntimeError('重名猫天赋核对页面变化')
            seen.update(page_talents(self.recognizer,image));empty=max(empty,empty_slots(self.recognizer,image))
            if position!='top' and len(chains(seen,self.recognizer.talents))==len(seen) and len(seen)+empty==5:break
            if position!='bottom-retry2':self.device.swipe(1010,515,1010,205,650)
        if len(chains(seen,self.recognizer.talents))!=len(seen) or len(seen)+empty!=5 or seen!=expected:
            raise RuntimeError('重名猫的当前天赋与目标实例不一致或未读齐，未提交改名')
        self.device.click(42,30)
        detail=self._capture(f"rename-{plan['id']}-identity-return.png")
        name=self.recognizer.ocr.nickname(detail)
        if self.recognizer.page(detail)!='cattery' or not name['consistent'] or name['value']!=plan['current']:
            raise RuntimeError('重名猫核对后未返回原详情，停止改名')

    def _update_local(self, plan):
        rows = read_csv(INVENTORY)
        item = next((row for row in rows if row["instance_id"] == plan["id"]), None)
        if item is None or item["nickname"] != plan["current"]:
            raise RuntimeError("游戏改名已成功，但本地库存状态发生变化；请手动复核")
        item["nickname"] = plan["target"]
        save_inventory(rows)

    def _rename_one(self, plan):
        self._check_stop()
        self._verify_position(plan)
        self.device.click(180, 583)
        popup = self._capture(f"rename-{plan['id']}-dialog.png")
        if self._rename_cooldown(popup):raise NameCooldown('游戏提示更名冷却，已保留待改名项')
        if not self._is_rename_dialog(popup):
            raise RuntimeError("未看到更名弹窗，停止")
        self.device.click(610, 329, pause=0.3)
        self.device.input_text(plan["target"])
        entered = self._capture(f"rename-{plan['id']}-typed.png")
        field = best_text(self.recognizer.ocr.read(entered, (490, 300, 335, 65)))
        if field["value"] != plan["target"] or field["confidence"] < 0.9:
            self.device.back()  # Hide any Android keyboard.
            self.device.click(510, 453)
            raise RuntimeError("中文昵称输入未通过确认前 OCR，已取消更名")
        if self._input_overlay_visible(entered):
            # Android's editor confirmation commits the text to the game;
            # BACK cancels editing on this emulator instead of accepting it.
            self.device.click(1198, 670, pause=1.0)
        confirmation = self._capture(f"rename-{plan['id']}-confirmation.png")
        if self._input_overlay_visible(confirmation) or not self._is_rename_dialog(confirmation):
            raise RuntimeError("输入层尚未关闭或更名弹窗消失，未执行游戏确认")
        committed = self.recognizer.ocr.consensus(confirmation, (490, 300, 335, 65))
        if not committed['consistent'] or committed['value'] != plan['target']:
            self.device.click(510, 453)
            raise RuntimeError('输入完成后昵称未保留，已取消更名，未执行游戏确认')
        if getattr(self, 'stop_event', None) and self.stop_event.is_set():
            self.device.click(510, 453)
            self._check_stop()
        self.journal['items'][-1]['status'] = 'submitted'
        self._save()
        self.device.click(784, 453, pause=1.7)
        read_back = False
        for attempt in range(3):
            suffix = 'verified' if attempt == 0 else f'verified-read{attempt + 1}'
            verified = self._capture(f"rename-{plan['id']}-{suffix}.png")
            if self._rename_cooldown(verified):
                self.journal['items'][-1]['status']='cooldown'
                self._save()
                raise NameCooldown('游戏提示更名冷却，已保留待改名项')
            if self._contains(verified, (450, 285, 430, 85), '存在屏蔽字'):
                self.journal['items'][-1]['status'] = 'rejected'
                self.journal['items'][-1].setdefault('rejected_names', []).append(plan['target'])
                self._save()
                raise NameRejected('游戏明确提示存在屏蔽字')
            after = self.recognizer.ocr.nickname(verified)
            if after["value"] == plan["target"] and after['consistent']:
                read_back = True
                break
            time.sleep(1.0)
        if not read_back:
            raise RuntimeError("已提交游戏更名，但改名后 OCR 未能确认；请勿当日重试此猫")
        self._update_local(plan)
        update_scan_nickname(self.stage,plan,after,verified)

    def _rename_cooldown(self,image):
        words=''.join(x['text'] for x in self.recognizer.ocr.read(image,(350,245,620,280))).replace(' ','')
        return any(text in words for text in ('更名时间未到','更名冷却','每天只能更名一次','24小时内只能更名一次','每日只能更名一次')) or bool(re.search(r'还需要.+后才能再次更名',words))

    def run(self):
        try:
            for plan in self.plans:
                self._check_stop()
                item = {"id": plan["id"], "current": plan["current"],
                        "target": plan["target"], "status": "running"}
                self.journal["items"].append(item)
                self._save()
                original = plan['target']
                reserved = {p['target'] for p in self.plans if p['id'] != plan['id']}
                reserved.update(r['nickname'] for r in read_csv(INVENTORY) if r['instance_id'] != plan['id'])
                for attempt in range(3):
                    try:
                        self._rename_one(plan)
                        item['status'] = 'verified'
                        if plan['target'] != original:
                            remember_rejection(original, plan['target'], str(self.history_path))
                        break
                    except NameCooldown as error:
                        item['status']='cooldown';item['reason']=str(error)
                        frame=self._capture(f"rename-{plan['id']}-cooldown.png")
                        if self._is_rename_dialog(frame) or self._rename_cooldown(frame):
                            self.device.click(510,453)
                            frame=self._capture(f"rename-{plan['id']}-cooldown-closed.png")
                        old=self.recognizer.ocr.nickname(frame)
                        if self.recognizer.page(frame)!='cattery' or not old['consistent'] or old['value']!=plan['current']:
                            raise RuntimeError('更名冷却后未能确认仍是原昵称，暂停检查')
                        self._save()
                        break
                    except NameRejected:
                        if plan.get('strict_target'):
                            raise RuntimeError('已确认昵称被游戏屏蔽，已停止；请讨论调整命名规则后再确认，不自动换字重试')
                        # A rejection toast is definitive, but recheck the old
                        # name and selected instance before attempting an alias.
                        self._verify_position(plan)
                        alternative = fallback_name(plan, 0, reserved | set(item.get('rejected_names', [])))
                        remember_rejection(plan['target'], alternative if attempt < 2 else None, str(self.history_path))
                        if not alternative or attempt == 2:
                            item['status'] = 'skipped_blocked'
                            break
                        plan['target'] = alternative
                        item['target'] = alternative
                        item['status'] = 'running'
                        self._save()
                self._save()
            self.journal["status"] = "complete"
            self.journal['cooldown_count']=sum(i['status']=='cooldown' for i in self.journal['items'])
            if self.journal['cooldown_count']:
                self.journal['error']=f"{self.journal['cooldown_count']} 只更名冷却，保留待改名清单，可稍后继续"
            if self.mode == "pilot" and all(i['status'] == 'verified' for i in self.journal['items']):
                safe_write_json(RUNTIME / "pilot.json",
                                {"run_id": self.stage["run_id"], "date": date.today().isoformat(),
                                 'device_serial': self.device.serial, 'input_profile': INPUT_PROFILE,
                                 "verified_at": datetime.now().isoformat()})
        except RenameStopped as error:
            self.journal['status'] = 'stopped'
            self.journal['error'] = str(error)
            if self.journal['items'] and self.journal['items'][-1]['status'] == 'running':
                self.journal['items'][-1]['status'] = 'stopped'
        except Exception as error:
            self.journal["status"] = "failed"
            self.journal["error"] = str(error)
            if self.journal["items"] and self.journal["items"][-1]["status"] == "running":
                self.journal["items"][-1]["status"] = "needs_review"
            elif self.journal['items'] and self.journal['items'][-1]['status'] == 'submitted':
                self.journal['items'][-1]['status'] = 'result_unknown'
            try:
                self._capture("rename-failure.png")
            except Exception:
                pass
        try:
            self._save()
            return self.journal
        finally:
            self.device.close()


class NameRejected(RuntimeError):
    pass


class RenameStopped(RuntimeError):
    pass


class NameCooldown(RuntimeError):
    pass

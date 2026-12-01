"""Conservative MaaFramework ADB scanner. It never confirms talent reset."""

from __future__ import annotations

import csv
import json
import re
import subprocess
import time
import os
from collections import Counter
from datetime import datetime
from pathlib import Path

import cv2
from maa.controller import AdbController
from maa.toolkit import Toolkit

from .recognition import ROOT, Recognizer, read_csv
from .device_settings import selected_serial
from .storage import RUNS, RUNTIME, safe_write_json, safe_write_text, validate_record
from .verification import audit_stage, audit_record, current_talents_are_initial, policy

FIXED = ROOT / "game/data/azur_lane/commander_cats/commander_cat_fixed_routes.csv"
SCAN_SCROLL_STEP = 148


def assert_alas_closed():
    output = subprocess.run(["powershell", "-NoProfile", "-Command",
                             "Get-Process | Select-Object -ExpandProperty ProcessName"],
                            capture_output=True, text=True, errors="replace", check=True).stdout.lower()
    if any(name.strip() in ("alas", "azurlaneautoscript") for name in output.splitlines()):
        raise RuntimeError("请先完全退出 ALAS，再开始指挥猫扫描或改名")


class Device:
    def __init__(self, serial: str | None = None, stop_event=None):
        self.stop_event = stop_event
        self.timings = {'screenshots': 0, 'screenshot_seconds': 0.0, 'clicks': 0, 'wait_seconds': 0.0}
        assert_alas_closed()
        self._lease = None
        if os.name == 'nt':
            import msvcrt
            RUNTIME.mkdir(parents=True, exist_ok=True)
            lease = (RUNTIME / 'device-operation.lock').open('a+b')
            lease.seek(0, 2)
            if lease.tell() == 0:
                lease.write(b'0')
                lease.flush()
            lease.seek(0)
            try:
                msvcrt.locking(lease.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                lease.close()
                raise RuntimeError('另一个 AzurCat 任务正在操作模拟器') from None
            self._lease = lease
        serial = serial or selected_serial()
        matches = [item for item in Toolkit.find_adb_devices() if item.address == serial]
        if not matches and serial.startswith("127.0.0.1:"):
            known = Toolkit.find_adb_devices()
            adb = known[0].adb_path if known else Path("C:/leidian/LDPlayer9/adb.exe")
            if adb.is_file():
                subprocess.run([str(adb), "connect", serial], capture_output=True,
                               text=True, timeout=10, check=False)
                matches = [item for item in Toolkit.find_adb_devices() if item.address == serial]
        if len(matches) != 1:
            raise RuntimeError(f"未找到唯一的模拟器设备 {serial}")
        device = matches[0]
        self.serial = serial
        self.controller = AdbController(device.adb_path, device.address,
                                        device.screencap_methods, device.input_methods,
                                        device.config)
        if not self.controller.post_connection().wait().status.succeeded:
            raise RuntimeError("无法连接模拟器")
        self.screenshot()

    def close(self):
        lease = getattr(self, '_lease', None)
        if lease is not None:
            self._lease = None
            lease.close()  # Closing the handle releases its Windows byte-range lock.

    def __del__(self):
        self.close()

    def screenshot(self):
        started = time.perf_counter()
        job = self.controller.post_screencap().wait()
        self.timings['screenshots'] += 1
        self.timings['screenshot_seconds'] += time.perf_counter() - started
        image = job.get() if job.status.succeeded else None
        if image is None:
            raise RuntimeError("模拟器截图失败")
        if image.shape[:2] != (720, 1280):
            raise RuntimeError(f"模拟器分辨率应为 1280×720，当前为 {image.shape[1]}×{image.shape[0]}")
        return image

    def click(self, x: int, y: int, pause: float = 0.9):
        self.check_stop()
        if 15 <= x <= 90 and 100 <= y <= 180:
            raise RuntimeError('禁止点击图像展示入口')
        if not self.controller.post_click(x, y).wait().status.succeeded:
            raise RuntimeError(f"模拟器点击失败：{x},{y}")
        time.sleep(pause)
        self.timings['clicks'] += 1
        self.timings['wait_seconds'] += pause

    def check_stop(self):
        if self.stop_event is not None and self.stop_event.is_set():
            raise RuntimeError('用户已停止任务')

    def swipe(self, x1: int, y1: int, x2: int, y2: int, duration: int = 650):
        self.check_stop()
        started=time.perf_counter()
        if not self.controller.post_swipe(x1, y1, x2, y2, duration).wait().status.succeeded:
            raise RuntimeError("模拟器翻页失败")
        time.sleep(1.2)
        self.timings['swipes']=self.timings.get('swipes',0)+1
        self.timings['swipe_seconds']=self.timings.get('swipe_seconds',0)+time.perf_counter()-started

    def input_text(self, value: str):
        self.check_stop()
        if not self.controller.post_input_text(value).wait().status.succeeded:
            raise RuntimeError("模拟器文字输入失败")
        time.sleep(0.8)

    def is_cat_rest_reward(self, recognizer, image) -> bool:
        words = "".join(item.get("text", "") for item in
                        recognizer.ocr.read(image, (780, 450, 475, 260)))
        return all(fragment in words for fragment in
                   ("指挥官不在", "共获得", "经验喵", "确定"))

    def confirm_cat_rest_reward(self):
        self.click(1164, 626)

    def is_google_play_prompt(self, recognizer, image) -> bool:
        words = "".join(item.get("text", "") for item in
                        recognizer.ocr.read(image, (230, 40, 815, 135)))
        compact = words.replace(" ", "")
        return "安装GooglePlay服务" in compact and "GooglePlay商店" in compact

    def dismiss_google_play_prompt(self, recognizer):
        if not self.is_google_play_prompt(recognizer,self.screenshot()):return
        self.swipe(620,100,1200,100,350)
        if self.is_google_play_prompt(recognizer,self.screenshot()):
            raise RuntimeError('系统横幅仍未关闭，请手动划走“安装 Google Play 服务”横幅')

    def back(self):
        self.check_stop()
        if not self.controller.post_click_key(4).wait().status.succeeded:
            raise RuntimeError("模拟器返回键失败")
        time.sleep(1.0)


def save_image(path: Path, image):
    path.parent.mkdir(parents=True, exist_ok=True)
    if not cv2.imwrite(str(path), image):
        raise RuntimeError(f"无法保存截图：{path}")


def best_text(items):
    cleaned = [item for item in items if item.get("text", "").strip()]
    if not cleaned:
        return {"value": "", "confidence": 0.0}
    winner = max(cleaned, key=lambda item: item.get("score", 0))
    return {"value": winner["text"].strip(), "confidence": round(winner["score"], 4)}


def align_cattery_grid(device: Device, recognizer: Recognizer):
    """Align the first visible nickname row to the 1280×720 grid coordinates."""
    for attempt in range(6):
        image = device.screenshot()
        if recognizer.page(image) != "cattery":
            raise RuntimeError("列表垂直校准时不在猫窝页面")
        candidates = [item["box"][1] for item in recognizer.ocr.read(image, (720, 130, 530, 430))
                      if item.get("score", 0) >= 0.75 and len(item.get("text", "")) >= 3
                      and "编队中" not in item["text"]
                      and 155 <= item["box"][1] <= 333 and item["box"][2] >= 38]
        if not candidates:
            if attempt < 5:
                time.sleep(.4)
                continue
            raise RuntimeError("多次等待后仍未读到猫窝首行昵称，无法校准列表位置")
        difference = 238 - min(candidates)
        if abs(difference) <= 10:
            return
        if abs(difference) > 95:
            raise RuntimeError("猫窝列表偏移过大，停止扫描以避免漏猫")
        device.swipe(1180, 215, 1180, 215 + difference, duration=850)
    raise RuntimeError("猫窝列表垂直校准未收敛")


def cattery_at_top(image):
    # The rail shifts horizontally between captures; isolate the yellow thumb
    # within the rail rather than testing one fixed column or nearby decoration.
    bar = image[130:555, 1245:1265]
    mask = ((bar[:, :, 0] < 170) & (bar[:, :, 1] > 145)
            & (bar[:, :, 2] > 175)).astype('uint8')
    count, _, stats, _ = cv2.connectedComponentsWithStats(mask)
    return any(4 <= width <= 16 and height >= 8 and area >= 40 and y <= 25
               for x, y, width, height, area in stats[1:count])


def scroll_cattery_to_top(device: Device, recognizer: Recognizer):
    for _ in range(18):
        image = device.screenshot()
        if recognizer.page(image) != "cattery":
            # List motion or loading can briefly hide the title. Observe again
            # before issuing another swipe; never swipe an unknown page.
            for _ in range(2):
                time.sleep(.35)
                image=device.screenshot()
                if recognizer.page(image)=='cattery':break
            else:raise RuntimeError("回到猫窝顶部时页面发生变化")
        if cattery_at_top(image):
            return
        device.swipe(1180, 215, 1180, 515)
    raise RuntimeError("无法将猫窝列表滚动到顶部")


def grid_scroll_shift(baseline, current):
    # The game can scroll nearly two rows after selecting a middle-row cat.
    # Compare only the overlapping list area, including labels, then require
    # a unique match before moving. A full aligned-grid check follows.
    hits=[]
    for shift in range(-265,266):
        top=max(135,135-shift); bottom=min(550,550-shift)
        score=float(cv2.absdiff(baseline[top:bottom,735:1240],
                               current[top+shift:bottom+shift,735:1240]).mean())
        hits.append((score,shift))
    score,shift=min(hits)
    alternative=min(s for s,y in hits if abs(y-shift)>24)
    if score>18 or alternative-score<5:
        raise RuntimeError('列表滚动位置无法唯一确认，请重新扫描')
    return shift


def restore_grid_position(device: Device, baseline):
    """Undo game-driven scroll changes after returning from a cat's talent page."""
    for _ in range(4):
        image = device.screenshot()
        shift = grid_scroll_shift(baseline, image)
        # Sub-ten-pixel drags can fall below Android's touch slop. The full
        # grid verifier searches +/-12 px before any next slot is selected.
        if abs(shift) <= 10:
            return image
        device.swipe(1180, 400, 1180, 400 - shift, duration=850)
    raise RuntimeError("返回猫窝后无法恢复原列表位置")


def swipe_cattery_page(device, step):
    if step is None:  # Navigation for scans recorded before short drags were saved.
        device.swipe(1180, 514, 1180, 215)
    else:
        device.swipe(1180, 450, 1180, 450 - step, duration=850)


def same_grid_order(recognizer: Recognizer, baseline, current) -> bool:
    # A four-pixel scroll changes OCR and template classifications, especially
    # where the footer clips the last row. Compare the list image itself after
    # aligning its vertical position; all twelve avatar crops must still match.
    reference = baseline[180:460, 735:1240]
    score, shift = min((float(cv2.absdiff(reference, current[180 + offset:460 + offset,
                                                          735:1240]).mean()), offset)
                       for offset in range(-12, 13))
    if score > 20:
        return False
    for y in (143, 291, 439):
        for x in (735, 859, 990, 1118):
            old = baseline[y + 12:y + 75, x + 12:x + 75]
            new = current[y + shift + 12:y + shift + 75, x + 12:x + 75]
            if float(cv2.absdiff(old, new).mean()) > 20:
                return False
    return True


def grid_overlap(before_image, current_image, before_count: int, current_count: int,
                 before_items=None, current_items=None) -> int:
    """Require matching instance labels as well as portraits on live pages.

    Portraits identify species, never an individual cat. Missing/clipped labels
    are insufficient evidence to discard records as overlapping.
    """
    columns = (735, 859, 990, 1118)
    rows = (143, 291, 439)

    def avatar(image, slot, offset=0):
        x, y = columns[slot % 4], rows[slot // 4] + offset
        return image[y + 12:y + 75, x + 12:x + 75]

    for size in range(min(before_count, current_count), 3, -1):
        # Vertical scrolling preserves columns. A non-row overlap would imply
        # an unexplained reorder, not a safely discardable duplicate.
        if size % 4:
            continue
        if before_items is not None or current_items is not None:
            if before_items is None or current_items is None:
                continue
            pairs = zip(before_items[-size:], current_items[:size])
            def reliable_same(left, right):
                a, b = left['nickname'], right['nickname']
                return (a.get('confidence', 0) >= .85 and b.get('confidence', 0) >= .85
                        and a['value'].strip() and a['value'].strip() == b['value'].strip()
                        and left['cat_id']['value'] == right['cat_id']['value'])
            if not all(reliable_same(a, b) for a, b in pairs):
                continue
        for shift in range(-24, 25):
            differences = [float(cv2.absdiff(avatar(before_image, before_count - size + index),
                                             avatar(current_image, index, shift)).mean())
                           for index in range(size)]
            if max(differences) < 20 and sum(differences) / size < 12:
                return size
    return 0


def visible_grid_items(recognizer: Recognizer, image):
    """Nominate occupied slots; species and identity are verified in detail.

    White-haired cats have little saturation. Texture plus a nameplate is
    independent evidence of occupancy, not evidence of a known species.
    """
    items = []
    for item in recognizer.grid(image):
        x, y, _, _ = item["bounds"]
        avatar = image[y + 5:y + 85, x:x + 88]
        saturation = float(cv2.cvtColor(avatar, cv2.COLOR_BGR2HSV)[:, :, 1].mean())
        contrast = float(cv2.cvtColor(avatar, cv2.COLOR_BGR2GRAY).std())
        name = item.get('nickname', {})
        named_white_avatar = (contrast >= 30 and bool(name.get('value', '').strip())
                              and name.get('confidence', 0) >= .3)
        if saturation >= 25 or named_white_avatar:
            items.append(item)
    return items


class Scanner:
    def __init__(self, on_progress=None, resume_stage=None, stop_event=None, quick=False):
        self.recognizer = Recognizer()
        self.device = Device()
        self.device.stop_event = stop_event
        self.on_progress = on_progress or (lambda stage: None)
        self.quick = quick
        from .sync_inventory import EvidenceCache
        self.cache = EvidenceCache(self.device.serial) if quick else None
        if resume_stage:
            if resume_stage.get("status") not in ("failed", "running") or resume_stage.get("applied"):
                raise ValueError("此扫描记录不可恢复")
            if resume_stage.get("device_serial") != self.device.serial:
                raise ValueError("模拟器端口已变化，无法恢复旧扫描")
            self.stage = json.loads(json.dumps(resume_stage))
            self.resume_count = len(self.stage["cats"])
            self.stage["status"] = "running"
            self.stage["error"] = ""
            self.stage.pop('failure_image', None)
            self.run_id = self.stage["run_id"]
        else:
            self.run_id = datetime.now().strftime("%Y%m%d-%H%M%S")
            self.stage = {"run_id": self.run_id, "status": "running", "expected_count": None,
                          "device_serial": self.device.serial,
                          "cats": [], "pages": [], "error": "", "continuous_pages": True}
            self.resume_count = 0
        self.run_dir = RUNS / self.run_id
        self.stage_path = self.run_dir / "scan.json"
        self.stage['sync_mode'] = 'quick' if quick else 'full'
        if quick:
            self.stage['rename_plan']=dict(status='deferred',items=[],
                error='快速同步已匹配库存；本轮不改名。需要统一改名时勾选“完整扫描并改名”。')
        self.fixed_ids = {row["cat_id"] for row in read_csv(FIXED) if row["level"] == "0"}
        self._save()

    def _save(self):
        self.stage['timings'] = {**getattr(self.device, 'timings', {}),
                                 **getattr(self.recognizer, 'timings', {})}
        self.stage['timings']['settle_seconds'] = getattr(self, '_settle_seconds', 0.0)
        safe_write_json(self.stage_path, self.stage)
        safe_write_text(RUNTIME / "current_run.txt", self.run_id)
        self.on_progress(self.stage)

    def _capture(self, name):
        image = self.device.screenshot()
        # Ignore the animated character; require the UI panel to settle.
        for _ in range(8):
            self.device.check_stop()
            started = time.perf_counter()
            time.sleep(0.25)
            self._settle_seconds = getattr(self, '_settle_seconds', 0.0) + time.perf_counter() - started
            after = self.device.screenshot()
            difference = cv2.absdiff(image[90:675, 710:1265], after[90:675, 710:1265])
            if float(difference.mean()) < 2.0:
                image = after
                break
            image = after
        else:
            save_image(self.run_dir / name, image)
            raise RuntimeError('页面仍在变化，请等待游戏加载完毕后继续扫描')
        save_image(self.run_dir / name, image)
        return image

    def _contains(self, image, roi, text):
        return text in "".join(item.get("text", "") for item in self.recognizer.ocr.read(image, roi))

    def enter_cattery(self):
        unknown_frames = 0
        for _ in range(6):
            image = self._capture("navigation.png")
            page = self.recognizer.page(image)
            if page == 'unknown' and self.recognizer.upside_down_cattery(image):
                raise RuntimeError('猫窝截图倒转了 180°，请将模拟器画面恢复正向后继续')
            if self._contains(image, (350, 90, 270, 80), '天赋重置'):
                # Resume may start inside the read-only reset preview. Close
                # its X; never use the confirmation control.
                self.device.click(882, 124)
                continue
            if self.device.is_cat_rest_reward(self.recognizer, image):
                save_image(self.run_dir / "cat-rest-reward-before.png", image)
                self.device.confirm_cat_rest_reward()
                self._capture("cat-rest-reward-after.png")
                continue
            if self.device.is_google_play_prompt(self.recognizer, image):
                self._capture("google-play-prompt.png")
                self.device.dismiss_google_play_prompt(self.recognizer)
                continue
            if page == 'cattery' and self.recognizer.cattery_count(image) is not None:
                return
            if page in ("talents", "feed"):
                self.device.click(42, 30, pause=1.5)
                continue
            if self._contains(image, (465, 640, 200, 76), "生活区"):
                self.device.click(562, 678)
                continue
            if self._contains(image, (545, 345, 200, 80), "指挥喵"):
                self.device.click(653, 475)
                continue
            unknown_frames += 1
            if unknown_frames == 3:
                raise RuntimeError('多次截图后仍无法识别游戏页面或弹窗，请查看截图并手动进入猫窝')
        raise RuntimeError("进入猫窝超时")

    def _confirmed_count(self, image):
        readings = []
        for attempt in range(4):
            if attempt:
                image = self._capture(f'count-recheck-{attempt}.png')
            count = self.recognizer.cattery_count(image) if self.recognizer.page(image) == 'cattery' else None
            readings.append(count)
            if count is not None and readings.count(count) >= 2:
                self.stage['count_readings'] = readings
                return count[0]
            if len({value for value in readings if value is not None}) > 1:
                break
        self.stage['count_readings'] = readings
        raise RuntimeError('无法一致读到猫窝当前数量与容量，请查看数量复核截图')

    def _identity(self, item, page):
        """Read only identity, never open talents; clipped labels are not IDs."""
        from .portrait import candidates
        baseline = cv2.imread(str(self.run_dir / f'page{page:02d}-grid.png'))
        aligned=restore_grid_position(self.device, baseline)
        if not same_grid_order(self.recognizer,baseline,aligned):
            raise RuntimeError('补读完整昵称前列表顺序发生变化')
        x,y,w,h=item['bounds']
        self.device.click(x+w//2,y+h//2)
        image=self._capture(f'page{page:02d}-slot{item["slot"]:02d}-identity.png')
        name=self.recognizer.ocr.nickname(image); portraits=candidates(image)
        limits = policy()
        if (not name.get('consistent') or len(portraits) < 2 or
                portraits[0]['inliers'] < limits['portrait_min_inliers'] or
                portraits[0]['inliers'] - portraits[1]['inliers'] < limits['portrait_min_margin']):
            raise RuntimeError('列表昵称不完整，详情身份仍未能确认')
        item['nickname']=name
        item['cat_id']=dict(item['cat_id'],value=portraits[0]['value'])
        item['identity_image']=f'page{page:02d}-slot{item["slot"]:02d}-identity.png'
        aligned=restore_grid_position(self.device,baseline)
        if not same_grid_order(self.recognizer,baseline,aligned):
            raise RuntimeError('补读完整昵称后列表顺序发生变化')

    def _overlap(self, before, image, previous, current, page):
        candidate = grid_overlap(before, image, len(previous), len(current))
        if not candidate:
            return 0
        saved = {(r['page'], r['slot']): r for r in self.stage['cats']}
        old = [saved.get((page - 1, row['slot']), row) for row in previous]

        def identity(row):
            return row['cat_id']['value'], row['nickname']['value'].strip()

        def full_name(row):
            name = row['nickname']
            return (name.get('consistent') or name.get('confidence', 0) >= .95) and bool(
                name['value'].strip()) and not re.search(r'[.…。]', name['value'])

        for known, now in zip(old[-candidate:], current[:candidate]):
            if not full_name(known):
                return 0
            if not full_name(now) or identity(known) != identity(now):
                self._identity(now, page)
            if identity(known) != identity(now):
                return 0
        preceding = Counter(map(identity, old))
        incoming = Counter(map(identity, current))
        if any(preceding[key] != 1 or incoming[key] != 1 for key in map(identity, current[:candidate])):
            return 0
        return candidate

    def _fixed_initial(self, cat_id):
        for row in read_csv(FIXED):
            if row["cat_id"] == cat_id and row["level"] == "0":
                return [{"value": item.strip(), "confidence": 1.0, "source": "fixed_route"}
                        for item in row["talent_ids"].split(" + ")]
        return []

    def _detail(self, grid_item, page_index, retry_depth=0):
        for key in ('reuse_initial','sync_identity','identity_image'):
            grid_item.pop(key,None)
        grid_item.pop('initial_image', None)
        grid_item.pop('archived_initial', None)
        grid_item.pop('needs_review', None)
        grid_item.pop('current_evidence', None)
        def flag(message):
            existing = grid_item.get("needs_review", "")
            if message not in existing:
                grid_item["needs_review"] = "；".join(filter(None, (existing, message)))

        x, y, width, height = grid_item["bounds"]
        self.device.click(x + width // 2, y + height // 2)
        detail_image = self._capture(f"page{page_index:02d}-slot{grid_item['slot']:02d}-detail.png")
        from .portrait import require_known
        for portrait_retry in range(3):
            try:
                species = require_known(detail_image)
                if species != grid_item['cat_id']['value']:
                    raise ValueError('列表头像与详情立绘不一致，暂停选择天赋路线')
                break
            except ValueError as exc:
                if portrait_retry==2:
                    self.stage['unresolved_species'] = dict(page=page_index,slot=grid_item['slot'],
                        image=f"page{page_index:02d}-slot{grid_item['slot']:02d}-detail.png",error=str(exc))
                    raise
                detail_image=self._capture(f"page{page_index:02d}-slot{grid_item['slot']:02d}-portrait-retry{portrait_retry+1}.png")
        if portrait_retry:
            save_image(self.run_dir / f"page{page_index:02d}-slot{grid_item['slot']:02d}-detail.png", detail_image)
        grid_item['list_nickname'] = dict(grid_item['nickname'])
        nickname = self.recognizer.ocr.nickname(detail_image)
        grid_item['detail_nickname'] = nickname
        if nickname['consistent']:
            grid_item['nickname'] = nickname
        rarity = best_text(self.recognizer.ocr.read(detail_image, (55, 558, 110, 60)))
        grid_item["rarity"] = rarity
        level = best_text(self.recognizer.ocr.read(detail_image, (350, 580, 115, 50)))
        definition = self.recognizer.species.get(grid_item["cat_id"]["value"])
        if definition and rarity["value"] and rarity["value"] != definition["rarity"]:
            flag("详情稀有度与头像识别的猫种不一致")
        grid_item["initial_talents"] = []
        grid_item["detail_image"] = f"page{page_index:02d}-slot{grid_item['slot']:02d}-detail.png"
        cat_id = grid_item["cat_id"]["value"]
        if grid_item["cat_id"]["confidence"] < 0.35:
            flag("猫种头像识别置信度偏低，请核对详情截图")
        if cat_id in self.fixed_ids:
            grid_item["initial_talents"] = self._fixed_initial(cat_id)
            from .scan_training import capture_fixed
            capture_fixed(self,grid_item,detail_image,FIXED)
            return
        self.device.click(53, 350)
        opened = self.device.screenshot()
        if self.recognizer.page(opened) == "cattery" and nickname["value"] and \
                best_text(self.recognizer.ocr.read(opened, (180, 555, 165, 52)))["value"] == nickname["value"]:
            self.device.click(53, 350, pause=1.5)
            opened = self.device.screenshot()
        if self.recognizer.page(opened) != "talents":
            if retry_depth == 0 and self.device.is_google_play_prompt(self.recognizer, opened):
                save_image(self.run_dir / f"page{page_index:02d}-slot{grid_item['slot']:02d}-system-prompt.png",
                           opened)
                self.device.back()
                baseline = cv2.imread(str(self.run_dir / f"page{page_index:02d}-grid.png"))
                if self.recognizer.page(self.device.screenshot()) != "cattery" or not same_grid_order(
                        self.recognizer, baseline, restore_grid_position(self.device, baseline)):
                    raise RuntimeError("关闭系统提示后未能确认原猫窝列表位置")
                return self._detail(grid_item, page_index, retry_depth=1)
            raise RuntimeError("打开天赋页后页面不符合预期，扫描停止")
        # Talent scroll position persists across cats. Start at the top so an
        # untrained cat's initial talents are all visible before seeking reset.
        for _ in range(3):
            self.device.swipe(1010, 215, 1010, 535)
        from .scan_training import capture_current
        current_frames=capture_current(self,grid_item,page_index)
        found_reset = False
        unspent_source = False
        first_talent_image = None
        for attempt in range(9):
            talent_image = current_frames[1] if attempt==0 else self._capture(f"page{page_index:02d}-slot{grid_item['slot']:02d}-talents.png")
            if self.recognizer.page(talent_image) != "talents":
                if retry_depth == 0 and self.device.is_google_play_prompt(self.recognizer, talent_image):
                    save_image(self.run_dir / f"page{page_index:02d}-slot{grid_item['slot']:02d}-system-prompt.png",
                               talent_image)
                    self.device.dismiss_google_play_prompt(self.recognizer)
                    baseline = cv2.imread(str(self.run_dir / f"page{page_index:02d}-grid.png"))
                    if self.recognizer.page(self.device.screenshot()) != "cattery" or not same_grid_order(
                            self.recognizer, baseline, restore_grid_position(self.device, baseline)):
                        raise RuntimeError("关闭系统提示后未能确认原猫窝列表位置")
                    return self._detail(grid_item, page_index, retry_depth=1)
                raise RuntimeError("打开天赋页后页面不符合预期，扫描停止")
            if first_talent_image is None:
                first_talent_image = current_frames[0]
                grid_item["talents_image"] = f"page{page_index:02d}-slot{grid_item['slot']:02d}-talents-top.png"
                save_image(self.run_dir / grid_item["talents_image"], first_talent_image)
                level_read = self.recognizer.ocr.level(detail_image)
                points_read = self.recognizer.ocr.consensus(talent_image, (1056, 607, 44, 40))
                match = re.fullmatch(r'LV[.]?(\d+)', level_read['value'].replace(' ', '').upper())
                number = int(match[1]) if match and level_read['consistent'] else None
                points = int(points_read['value']) if points_read['consistent'] and points_read['value'].isdigit() else None
                unspent_source = current_talents_are_initial(number, points, policy()['unspent_points_rule_verified'])
                if unspent_source:
                    break
            if self._contains(talent_image, (745, 570, 205, 100), "重置天赋"):
                found_reset = True
                break
            self.device.swipe(1110, 500, 1110, 190)
        if not found_reset:
            if unspent_source and first_talent_image is not None:
                detected = self.recognizer.talent_names(first_talent_image)
                candidates = [{"value": item["talent_id"], "confidence": item["confidence"],
                               "ocr": item["ocr"], "source": "level_one"} for item in detected]
                try:
                    validate_record(cat_id, grid_item["nickname"]["value"],
                                    [item["value"] for item in candidates])
                    grid_item["initial_talents"] = candidates
                    grid_item["initial_image"] = grid_item["talents_image"]
                    if len(candidates) < {"SSR": 3, "SR": 2, "R": 1}.get(
                            definition["rarity"] if definition else "", 3):
                        flag("1 级天赋数量少于该稀有度常见数量，请结合天赋页截图复核")
                except ValueError:
                    flag("未看到天赋重置入口；1 级天赋识别未能通过规则校验，请人工核对")
            else:
                flag("未看到天赋重置入口；请人工核对猫种和初始天赋")
        else:
            self._open_reset_preview(talent_image)
            reset_image = self._capture(f"page{page_index:02d}-slot{grid_item['slot']:02d}-initial.png")
            if not self._contains(reset_image, (350, 90, 270, 80), "天赋重置") and \
                    self.recognizer.page(reset_image) == "talents" and \
                    self._contains(reset_image, (745, 570, 205, 100), "重置天赋"):
                self._open_reset_preview(reset_image)
                reset_image = self._capture(f"page{page_index:02d}-slot{grid_item['slot']:02d}-initial.png")
            if not self._contains(reset_image, (350, 90, 270, 80), "天赋重置"):
                toast=''.join(r['text'] for r in self.recognizer.ocr.read(reset_image,(480,295,350,55)))
                cooldown=''.join(r['text'] for r in self.recognizer.ocr.read(reset_image,(741,609,120,43)))
                if '重置时间未到' in toast or re.search(r'\d{1,2}[:：]\d{2}[:：]\d{2}',cooldown):
                    from .initial_evidence import recover
                    save_image(self.run_dir/f"page{page_index:02d}-slot{grid_item['slot']:02d}-reset-cooldown.png",reset_image)
                    reset_image=recover(self.recognizer,grid_item,self.device.serial,
                        self.run_dir/f"page{page_index:02d}-slot{grid_item['slot']:02d}-initial.png")
                else:raise RuntimeError("未能确认天赋重置预览弹窗；请手动检查是否仍有弹窗")
            detected = self.recognizer.talent_names(reset_image, reset_dialog=True)
            grid_item["initial_talents"] = [
                {"value": item["talent_id"], "confidence": item["confidence"], "ocr": item["ocr"]}
                for item in detected
            ]
            grid_item["initial_image"] = f"page{page_index:02d}-slot{grid_item['slot']:02d}-initial.png"
            # The close X is the only allowed action in the reset popup.
            if not grid_item.get('archived_initial'):self.device.click(882, 124)
        self.device.click(42, 30, pause=1.5)
        returned = self.device.screenshot()
        if self.recognizer.page(returned) != "cattery":
            raise RuntimeError("关闭天赋预览后未返回猫窝，扫描停止")
        baseline = cv2.imread(str(self.run_dir / f"page{page_index:02d}-grid.png"))
        returned = restore_grid_position(self.device, baseline)
        again = self.recognizer.grid_slot(returned, grid_item["slot"])
        if not same_grid_order(self.recognizer, baseline, returned):
            raise RuntimeError("返回猫窝后列表位置变化，扫描停止以避免实例错位")
        grid_item['returned_list_nickname'] = again['nickname']

    def _open_reset_preview(self,image):
        # The daily cooldown shifts this button right by about 55 pixels.
        hits=[r for r in self.recognizer.ocr.read(image,(745,570,230,100))
              if r['text'].replace(' ','')=='重置天赋' and r.get('score',0)>=.9]
        if not hits:
            # Full-panel OCR sometimes reads 重 as 亚. Validate the entire
            # label in the two observed layouts, not a fuzzy text substitute.
            for roi in ((795,612,100,35),(850,610,100,39)):
                text=self.recognizer.ocr.consensus(image,roi)
                if text['consistent'] and text['value'].replace(' ','')=='重置天赋':
                    hits.append({'box':roi})
        if len(hits)!=1:raise RuntimeError('未能唯一定位重置预览按钮；不点击猜测坐标')
        x,y,w,h=hits[0]['box']
        self.device.click(int(x+w/2),int(y+h/2),pause=1.5)

    def _new_page(self, image, previous, previous_items, page, remaining, step):
        name = f'page{page:02d}-grid.png'
        for retry in range(3):
            if retry:
                step = max(48, SCAN_SCROLL_STEP // 2) if retry == 1 else 48
                self._return_to_previous_page(previous, page)
                swipe_cattery_page(self.device, step)
                align_cattery_grid(self.device, self.recognizer)
                image = self._capture(f'page{page:02d}-gap-retry{retry}.png')
            save_image(self.run_dir / name, image)
            items = visible_grid_items(self.recognizer, image)
            if previous is None:
                if len(items) <= remaining:
                    return image, items, 0, step
                raise RuntimeError('首屏猫窝占位数超过已复核的库存数量')
            if not same_grid_order(self.recognizer, previous, image):
                overlap = self._overlap(previous, image, previous_items, items, page)
                if 4 <= overlap < len(items) and len(items) - overlap <= remaining:
                    return image, items, overlap, step
        raise RuntimeError('多次短步翻页仍无法证实相邻页连续，已保留截图和已扫记录')

    def _return_to_previous_page(self, previous, page):
        try:
            aligned = restore_grid_position(self.device, previous)
            if same_grid_order(self.recognizer, previous, aligned):
                return
        except RuntimeError:
            self.device.check_stop()
        scroll_cattery_to_top(self.device, self.recognizer)
        align_cattery_grid(self.device, self.recognizer)
        for index in range(page):
            if index:
                swipe_cattery_page(self.device, self.stage['pages'][index].get('scroll_step'))
                align_cattery_grid(self.device, self.recognizer)
            baseline = cv2.imread(str(self.run_dir / f'page{index:02d}-grid.png'))
            if baseline is None or not same_grid_order(self.recognizer, baseline, self.device.screenshot()):
                raise RuntimeError('从顶部重走时未能核对旧页面，停止扫描')

    def run(self):
        try:
            self.enter_cattery()
            scroll_cattery_to_top(self.device, self.recognizer)
            align_cattery_grid(self.device, self.recognizer)
            previous_image = None
            processed = 0
            saved_by_position = {(cat['page'], cat['slot']): cat for cat in self.stage['cats']}
            if len(saved_by_position) != len(self.stage['cats']):
                raise RuntimeError('旧扫描包含重复位置，无法安全续扫')
            next_key = max((int(cat['scan_key'].rsplit('-', 1)[-1])
                            for cat in self.stage['cats']), default=0) + 1
            visited = set()
            previous_items = None
            first_image = self._capture('count-start.png') if self.stage.get('continuous_pages') else None
            if first_image is not None or self.stage['expected_count'] is None:
                confirmed = self._confirmed_count(first_image if first_image is not None else self.device.screenshot())
                if self.stage['expected_count'] not in (None, confirmed):
                    raise RuntimeError('恢复扫描时仓库数量已发生变化，请重新开始扫描')
                self.stage['expected_count'] = confirmed
            expected = self.stage['expected_count']
            step = None
            for page_index in range(max(18, (expected + 3) // 4 + 2)):
                page_name = f"page{page_index:02d}-grid.png"
                existing_page = page_index < len(self.stage['pages'])
                image = self.device.screenshot() if existing_page else self._capture(
                    f'page{page_index:02d}-candidate.png')
                if self.recognizer.page(image) != "cattery":
                    raise RuntimeError("翻页时离开了猫窝，扫描停止")
                if existing_page:
                    old = cv2.imread(str(self.run_dir / page_name))
                    if old is None:
                        raise RuntimeError("恢复扫描缺少旧页面截图")
                    image = restore_grid_position(self.device, old)
                    if not same_grid_order(self.recognizer, old, image):
                        raise RuntimeError(f"恢复扫描时第 {page_index + 1} 页猫种或昵称顺序变化，请重新开始")
                    image = old
                    current = visible_grid_items(self.recognizer, image)
                    metadata = self.stage['pages'][page_index]
                    overlap = metadata.get('overlap')
                    if overlap is None:
                        overlap = self._overlap(previous_image, image, previous_items, current, page_index) if page_index else 0
                    if not 0 <= overlap <= len(current) or metadata.get('visible', len(current)) != len(current):
                        raise RuntimeError('恢复扫描时已保存页面的占位或重叠数量变化，请重新开始')
                    if self.stage.get('continuous_pages') and page_index and overlap < 4:
                        raise RuntimeError('恢复扫描时旧页面缺少连续性证明，请重新开始')
                else:
                    image, current, overlap, step = self._new_page(
                        image, previous_image, previous_items, page_index, expected - processed, step)
                new_items = current[overlap:]
                if existing_page:
                    for row, proof in zip(current[:overlap], metadata.get('overlap_identity', [])):
                        if row['slot'] != proof['slot']:
                            raise RuntimeError('恢复扫描时重叠行槽位变化，请重新开始')
                        row.update(nickname=proof['nickname'], cat_id=proof['cat_id'])
                if processed + len(new_items) > expected:
                    raise RuntimeError('当前页与旧扫描数量不符，停止以避免重复入库')
                if not existing_page:
                    self.stage['pages'].append(dict(image=page_name, visible=len(current), overlap=overlap,
                        scroll_step=step, overlap_identity=[
                            {key: row[key] for key in ('slot', 'nickname', 'cat_id')} for row in current[:overlap]]))
                for item in new_items:
                    position = (page_index, item['slot'])
                    visited.add(position)
                    saved = saved_by_position.get(position)
                    if saved:
                        if saved['cat_id']['value'] != item['cat_id']['value']:
                            raise RuntimeError('恢复扫描时已扫描实例位置变化，请重新开始扫描')
                        processed += 1
                        continue
                    item['scan_key'] = f'{self.run_id}-{next_key:04d}'
                    next_key += 1
                    item["page"] = page_index
                    item["approved"] = False
                    if getattr(self,'cache',None):
                        # A second frame protects against transitional list OCR.
                        again=self.recognizer.grid_slot(self.device.screenshot(),item['slot'])
                        if not self.cache.matches(item,again):self._identity(item,page_index)
                        if self.cache.reuse(item,self.run_dir):
                            self.stage['cats'].append(item);processed+=1;self._save()
                            continue
                    self._detail(item, page_index)
                    for attempt in range(3):
                        verdict = audit_record(self.recognizer, item, self.run_dir)
                        item['recognition_attempts'] = attempt + 1
                        if (verdict['status'] == 'passed' and item.get('current_evidence',{}).get('verified')) or attempt == 2:
                            break
                        baseline = cv2.imread(str(self.run_dir / page_name))
                        current_image = restore_grid_position(self.device, baseline)
                        if not same_grid_order(self.recognizer, baseline, current_image):
                            raise RuntimeError('重读前猫窝位置变化，请重新扫描')
                        self._detail(item, page_index)
                    self.stage["cats"].append(item)
                    processed += 1
                    self._save()
                if processed == expected:
                    break
                previous_items = current
                previous_image = image
                next_page = page_index + 1
                step = (self.stage['pages'][next_page].get('scroll_step')
                        if next_page < len(self.stage['pages']) else SCAN_SCROLL_STEP)
                swipe_cattery_page(self.device, step)
                align_cattery_grid(self.device, self.recognizer)
            if visited != {(cat['page'], cat['slot']) for cat in self.stage['cats']}:
                raise RuntimeError('续扫页面覆盖与已保存实例不一致，库存未应用')
            self.stage['cats'].sort(key=lambda cat: (cat['page'], cat['slot']))
            expected = self.stage["expected_count"]
            if expected is None or len(self.stage["cats"]) != expected:
                raise RuntimeError(f"扫描到 {len(self.stage['cats'])} 只，游戏显示 {expected} 只；请复核翻页截图")
            self.stage["status"] = "complete"
            audit_stage(self.recognizer, self.stage, self.run_dir, reaudit=False)
        except Exception as error:
            self.stage["status"] = "failed"
            self.stage["error"] = str(error)
            try:
                self._capture('failure.png')
                self.stage['failure_image'] = 'failure.png'
            except Exception:
                for name in ('failure.png', 'navigation.png'):
                    if (self.run_dir / name).is_file():
                        self.stage['failure_image'] = name
                        break
        try:
            self._save()
            return self.stage
        finally:
            self.device.close()

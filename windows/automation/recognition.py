"""Offline and live screenshot recognition for the 1280x720 CN cat UI."""

from __future__ import annotations

import csv
import copy
import hashlib
import json
import re
import time
from collections import Counter, OrderedDict
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path

import cv2
import numpy as np
from maa.controller import CustomController
from maa.pipeline import JOCR
from maa.resource import Resource
from maa.tasker import Tasker

ROOT = Path(__file__).resolve().parents[1]
MODEL = ROOT / "automation/resource/model/ocr"
SPECIES = ROOT / "game/data/azur_lane/commander_cats/commander_cats.csv"
TALENTS = ROOT / "game/data/azur_lane/commander_cats/commander_cat_talents.csv"
AVATARS = ROOT / "game/data/azur_lane/assets/commander_cats"


class OfflineController(CustomController):
    """Supplies MaaFramework's tasker without touching a device."""

    def connect(self): return True
    def request_uuid(self): return "azurcat-offline"
    def start_app(self, intent): return False
    def stop_app(self, intent): return False
    def screencap(self): return np.zeros((720, 1280, 3), dtype=np.uint8)
    def click(self, x, y): return False
    def swipe(self, x1, y1, x2, y2, duration): return False
    def touch_down(self, contact, x, y, pressure): return False
    def touch_move(self, contact, x, y, pressure): return False
    def touch_up(self, contact): return False
    def click_key(self, keycode): return False
    def input_text(self, text): return False
    def key_down(self, keycode): return False
    def key_up(self, keycode): return False


class TextRecognizer:
    def __init__(self):
        self._read_cache = OrderedDict()
        self.cache_hits = 0
        self.read_seconds = 0.0
        self.resource = Resource()
        loaded = self.resource.post_ocr_model(MODEL).wait()
        if not loaded.status.succeeded:
            raise RuntimeError(f"无法加载本地 OCR 模型：{MODEL}")
        self.controller = OfflineController()
        if not self.controller.post_connection().wait().status.succeeded:
            raise RuntimeError("无法初始化离线识别器")
        self.tasker = Tasker()
        if not self.tasker.bind(self.resource, self.controller) or not self.tasker.inited:
            raise RuntimeError("无法初始化 MaaFramework OCR")

    def read(self, image: np.ndarray, roi: tuple[int, int, int, int], only_rec=False):
        # Cache only identical pixels and coordinates, never a previous screen's
        # interpreted state. This avoids repeatedly recognizing static controls.
        x,y,w,h=roi
        crop=image[y:y+h,x:x+w]
        key=(tuple(roi),only_rec,crop.shape,crop.dtype.str,
             hashlib.blake2b(crop.tobytes(),digest_size=16).digest())
        if key in self._read_cache:
            self.cache_hits += 1
            self._read_cache.move_to_end(key)
            return copy.deepcopy(self._read_cache[key])
        started = time.perf_counter()
        detail = self.tasker.post_recognition("OCR", JOCR(roi=roi, only_rec=only_rec), image).wait().get()
        self.read_seconds = getattr(self, 'read_seconds', 0.0) + time.perf_counter() - started
        if detail is None or not detail.nodes or not detail.nodes[0].recognition:
            return []
        result=detail.nodes[0].recognition.raw_detail.get("all", [])
        self._read_cache[key]=copy.deepcopy(result)
        if len(self._read_cache)>256:self._read_cache.popitem(last=False)
        return result

    def variants(self, image, roi, only_rec=False):
        x, y, w, h = roi
        crop = image[y:y+h, x:x+w]
        enlarged = cv2.resize(crop, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
        gray = cv2.cvtColor(enlarged, cv2.COLOR_BGR2GRAY)
        _, binary = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        return [self.read(image, roi, only_rec),
                self.read(enlarged, (0, 0, w*3, h*3), only_rec),
                self.read(cv2.cvtColor(binary, cv2.COLOR_GRAY2BGR), (0, 0, w*3, h*3), only_rec)]

    def consensus(self, image, roi):
        readings = []
        for items in self.variants(image, roi):
            items = sorted(items, key=lambda item: item['box'][0])
            readings.append(''.join(item['text'].strip() for item in items))
        value, votes = Counter(readings).most_common(1)[0]
        return {'value': value, 'confidence': 0, 'readings': readings,
                'consistent': bool(value) and votes >= 2, 'votes': votes}

    def level(self, image):
        readings=[];values=[]
        # The progress-bar edge can make LV look like 1V. Retry a tighter crop,
        # but never rewrite an ambiguous OCR character into a level.
        for roi in ((380,597,59,26),(382,598,54,24)):
            current=[''.join(item['text'].strip() for item in variant)
                     for variant in self.variants(image,roi)]
            parsed=[]
            for text in current:
                match=re.fullmatch(r'LV[.]?(\d+)',text.replace(' ','').upper())
                parsed.append(int(match[1]) if match and 1<=int(match[1])<=30 else None)
            readings.extend(current);values.extend(parsed)
            counts=Counter(v for v in parsed if v is not None)
            if counts:
                number,votes=counts.most_common(1)[0]
                if votes>=2 and all(v is None or v==number for v in values):
                    return dict(value=f'LV.{number}',confidence=0,readings=readings,
                                parsed_levels=values,votes=votes,consistent=True)
        return dict(value='',confidence=0,readings=readings,parsed_levels=values,votes=0,consistent=False)

    def nickname(self, image):
        # Tight crop excludes the rounded label border, which OCR reads as punctuation.
        result = self.consensus(image, (204, 569, 128, 23))
        full = self.read(image, (204, 565, 132, 32))
        full_text = ''.join(item['text'].strip() for item in sorted(full, key=lambda i: i['box'][0]))
        result['full_reading'] = full_text
        result['consistent'] = result['consistent'] and result['value'] == full_text
        if not result['consistent'] and full_text:
            # A known single-line ROI does not need a text detector, which can
            # clip a long final glyph at the rounded edge of the nickname box.
            lines = [''.join(item['text'].strip() for item in items)
                     for items in self.variants(image, (204, 569, 128, 23), only_rec=True)]
            result['single_line_readings'] = lines
            if lines.count(full_text) >= 2:
                result.update(value=full_text, consistent=True, source='single_line_crosscheck')
        sample_dir = ROOT / 'automation/resource/nickname_samples'
        labels_path = sample_dir / 'labels.json'
        if not result['consistent'] and labels_path.exists():
            crop = image[569:592, 204:332]
            candidates = set(result['readings'] + [full_text])
            for label in json.loads(labels_path.read_text(encoding='utf-8')):
                if label['value'] not in candidates:
                    continue
                template = cv2.imread(str(sample_dir / label['file']))
                if template is None or template.shape != crop.shape:
                    continue
                difference = cv2.absdiff(crop, template)
                # Very strict image agreement, including the disputed glyph.
                # Never apply a blanket l -> 1 substitution to other nicknames.
                changed = np.max(difference, axis=2) > 20
                if float(changed.mean()) <= 0.002 and float(difference.mean()) < 2:
                    result.update(value=label['value'], consistent=True,
                                  source='confirmed_visual_sample', sample=label['file'],
                                  sample_origin=label['source'])
                    break
        return result


def read_csv(path: Path):
    with path.open(encoding="utf-8-sig", newline="") as source:
        return list(csv.DictReader(source))


@dataclass
class Field:
    value: str
    confidence: float

    def as_dict(self):
        return {"value": self.value, "confidence": round(self.confidence, 4)}


class Recognizer:
    def __init__(self):
        self.ocr = TextRecognizer()
        self.species = {row["cat_id"]: row for row in read_csv(SPECIES)}
        self.talents = {row["talent_id"]: row for row in read_csv(TALENTS)}
        self.avatar_templates = {}
        self.avatar_sources = {}
        self.avatar_seconds = 0.0
        for path in AVATARS.glob("*.png"):
            icon = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
            if icon is not None and icon.shape[2] == 4:
                self.avatar_sources[path.stem] = icon
                scaled = cv2.resize(icon, (88, 85))
                mask = scaled[:, :, 3] > 100
                mask[65:, :] = False
                self.avatar_templates[path.stem] = (scaled[:, :, :3].astype(np.float32), mask)

    def page(self, image: np.ndarray) -> str:
        if image.shape[:2] != (720, 1280):
            return "unsupported_resolution"
        header = self.ocr.read(image, (700, 83, 210, 58))
        words = "".join(item.get("text", "") for item in header).replace('貓','猫').replace('窩','窝').replace('賦','赋')
        if "猫窝" in words:
            return "cattery"
        if "天赋" in words:
            return "talents"
        if "陪玩" in words:
            return "feed"
        if "指挥猫" in words:
            return "catlodge"
        return "unknown"

    @property
    def timings(self):
        return dict(ocr_seconds=self.ocr.read_seconds, avatar_seconds=self.avatar_seconds)

    def cattery_count(self, image):
        items = self.ocr.read(image, (705, 540, 105, 75))
        value = ''.join(item['text'] for item in items)
        match = re.search(r'(?<!\d)(\d+)\s*[/／]\s*(\d+)(?!\d)', value)
        if match:
            count, capacity = map(int, match.groups())
            if 0 <= count <= capacity and capacity > 0:
                return count, capacity
        return None

    def upside_down_cattery(self, image):
        turned = cv2.rotate(image, cv2.ROTATE_180)
        return self.page(turned) == 'cattery' and self.cattery_count(turned) is not None

    def avatar(self, image: np.ndarray, x: int, y: int) -> Field:
        candidates = self.avatar_candidates(image, x, y)
        return Field(candidates[0]['value'], candidates[0]['score']) if candidates else Field('', 0)

    def avatar_candidates(self, image, x, y):
        started = time.perf_counter()
        hits = []
        search = image[max(0,y-24):y+110, max(0,x-8):min(image.shape[1],x+124)].astype(np.float32)
        for cat_id, icon in self.avatar_sources.items():
            scores = []
            for width in (88, 96, 104, 112):
                height = round(width * icon.shape[0] / icon.shape[1])
                scaled = cv2.resize(icon, (width, height))
                rgb = scaled[:, :, :3].astype(np.float32)
                mask = scaled[:, :, 3] > 200
                mask[round(height*.72):, :] = False
                # Lock badges and unspent-point notifications occupy the
                # upper corners. They describe state, not cat species.
                mask[:round(height*.32),:round(width*.28)] = False
                mask[:round(height*.32),round(width*.72):] = False
                # matchTemplate still requires the entire array to fit, even
                # where the mask is zero. Remove transparent/excluded padding
                # so a vertically shifted avatar can match its visible pixels.
                ys, xs = np.nonzero(mask)
                if not len(xs):
                    continue
                left, right = xs.min(), xs.max() + 1
                top, bottom = ys.min(), ys.max() + 1
                rgb = rgb[top:bottom, left:right]
                mask = mask[top:bottom, left:right]
                height, template_width = mask.shape
                if search.shape[0] < height or search.shape[1] < template_width:
                    continue
                match = cv2.matchTemplate(search, rgb, cv2.TM_CCORR_NORMED, mask=mask.astype(np.uint8))
                match = np.nan_to_num(match, nan=-1, posinf=-1, neginf=-1)
                _, corr, _, (dx, dy) = cv2.minMaxLoc(match)
                error = float(np.abs(search[dy:dy+height, dx:dx+template_width] - rgb)[mask].mean()) / 255
                scores.append(corr * (1-error))
            if scores:
                hits.append((max(scores), cat_id))
        hits.sort(reverse=True)
        self.avatar_seconds = getattr(self, 'avatar_seconds', 0.0) + time.perf_counter() - started
        return [{'value': cat_id, 'score': round(score, 5)} for score, cat_id in hits[:3]]

    def grid(self, image: np.ndarray):
        if self.page(image) != "cattery":
            raise ValueError("画面不是猫窝列表")
        return [self.grid_slot(image, slot) for slot in range(12)]

    def grid_slot(self, image, slot):
        x = (735, 859, 990, 1118)[slot % 4]
        y = (143, 291, 439)[slot // 4]
        cat = self.avatar(image, x, y)
        text = sorted(self.ocr.read(image, (x-8, y+91, 112, 35)),
                      key=lambda item: item.get('score', 0), reverse=True)
        nickname = Field(text[0]['text'], text[0]['score']) if text else Field('', 0)
        return {'slot': slot, 'cat_id': cat.as_dict(), 'nickname': nickname.as_dict(),
                'bounds': [x, y, 88, 85]}

    def talent_names(self, image: np.ndarray, reset_dialog: bool = False):
        roi = (395, 227, 496, 305) if reset_dialog else (850, 145, 255, 450)
        names = self.ocr.read(image, roi)
        found = []
        for item in names:
            raw = item.get("text", "").strip()
            candidates = []
            for talent_id, talent in self.talents.items():
                label = talent["name"]
                ratio = SequenceMatcher(None, raw, label).ratio()
                if raw == label:
                    ratio = 1
                candidates.append((ratio, talent_id))
            ratio, talent_id = max(candidates)
            if ratio >= 0.72 and item.get("score", 0) >= 0.7:
                found.append({"talent_id": talent_id, "confidence": round(ratio * item["score"], 4),
                              "ocr": raw, "box": item["box"]})
        return found

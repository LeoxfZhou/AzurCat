"""Reviewable scan files and guarded inventory replacement."""

from __future__ import annotations

import csv
import json
import os
import re
import shutil
import time
import tempfile
from datetime import datetime
from pathlib import Path

from .recognition import ROOT, SPECIES, TALENTS, read_csv

RUNTIME = ROOT / "automation/runtime"
RUNS = ROOT / "automation/runs"
INVENTORY = ROOT / "game/user_data/azur_lane/commander_cat_inventory.csv"
FIELDNAMES = ("instance_id", "cat_id", "nickname", "initial_talent_ids")


def replace_file(source, destination):
    """Windows readers/scanners can briefly deny replacement; never truncate."""
    for attempt in range(7):
        try:
            os.replace(source,destination)
            return
        except PermissionError:
            if attempt==6:raise
            time.sleep(min(.02*2**attempt,.2))


def safe_write_json(path: Path, value: dict):
    safe_write_text(path,json.dumps(value,ensure_ascii=False,indent=2))


def safe_write_text(path: Path, value: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    # Unique files prevent two status writers from sharing a partially written
    # temporary file. Replacement remains atomic and preserves the previous file.
    fd,name=tempfile.mkstemp(prefix=path.name+'.',suffix='.tmp',dir=path.parent)
    temporary=Path(name)
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as stream:
            stream.write(value);stream.flush();os.fsync(stream.fileno())
        replace_file(temporary,path)
    finally:
        temporary.unlink(missing_ok=True)


def backup(path: Path):
    if not path.exists():
        return None
    suffix = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    target = path.with_name(f"{path.name}.backup-{suffix}")
    shutil.copy2(path, target)
    return target


def save_inventory(rows: list[dict]):
    INVENTORY.parent.mkdir(parents=True, exist_ok=True)
    target = INVENTORY.with_suffix(".csv.tmp")
    with target.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDNAMES)
        writer.writeheader()
        writer.writerows(rows)
        stream.flush()
        os.fsync(stream.fileno())
    # Record the largest allocated ID before publication; a failed write may leave
    # a harmless gap, but never makes a deleted identity available for reuse.
    counter = INVENTORY.with_name('commander_cat_instance_sequence.txt')
    greatest = max([int(counter.read_text()) if counter.exists() else 0] +
                   [int(r['instance_id'][3:]) for r in rows
                    if re.fullmatch(r'CAT\d+', r['instance_id'])])
    safe_write_text(counter, str(greatest))
    backup(INVENTORY)
    replace_file(target, INVENTORY)


def inventory_backups():
    return [{'name': path.name, 'bytes': path.stat().st_size}
            for path in sorted(INVENTORY.parent.glob(INVENTORY.name + '.backup-*'), reverse=True)
            if path.is_file()]


def restore_inventory(name):
    allowed = {item['name'] for item in inventory_backups()}
    if name not in allowed:
        raise ValueError('请选择现有库存备份')
    path = (INVENTORY.parent / name).resolve()
    if path.parent != INVENTORY.parent.resolve():
        raise ValueError('备份路径无效')
    rows = read_csv(path)
    ids = set()
    for row in rows:
        if set(row) != set(FIELDNAMES) or not row['instance_id'] or row['instance_id'] in ids:
            raise ValueError('备份格式或实例编号无效')
        validate_record(row['cat_id'], row['nickname'],
                        [value.strip() for value in row['initial_talent_ids'].split('+')])
        ids.add(row['instance_id'])
    if not rows:
        raise ValueError('备份没有库存记录')
    save_inventory(rows)  # Back up the current inventory before replacing it.
    return len(rows)


def validate_record(cat_id: str, nickname: str, talents: list[str]):
    species = {item["cat_id"]: item for item in read_csv(SPECIES)}
    definitions = {item["talent_id"]: item for item in read_csv(TALENTS)}
    if cat_id not in species:
        raise ValueError(f"未知猫种：{cat_id}")
    if not nickname or len(nickname) > 20 or re.search(r"[\r\n,]", nickname):
        raise ValueError("昵称为空、过长或包含非法字符")
    if len(set(talents)) != len(talents) or any(item not in definitions for item in talents):
        raise ValueError("初始天赋包含未知或重复 ID")
    if not talents:
        raise ValueError("初始天赋不能为空")
    fixed = ROOT / "game/data/azur_lane/commander_cats/commander_cat_fixed_routes.csv"
    fixed_initial = next((row["talent_ids"].split(" + ") for row in read_csv(fixed)
                          if row["cat_id"] == cat_id and row["level"] == "0"), None)
    if fixed_initial is not None:
        if sorted(talents) != sorted(fixed_initial):
            raise ValueError("固定成长猫的初始天赋与本地图鉴不符")
        return True
    family = [definitions[item]["family_id"] for item in talents]
    if len(set(family)) != len(family):
        raise ValueError("同一成长链重复出现")
    level_one = sum(definitions[item]["kind"] == "special" or
                    definitions[item]["level"] == "1" for item in talents)
    level_two = sum(definitions[item]["kind"] == "normal" and
                    definitions[item]["level"] == "2" for item in talents)
    allowed = {"SSR": {(3, 0), (2, 1), (0, 2)},
               "SR": {(2, 0), (0, 1)}, "R": {(1, 0)}}
    rarity = species[cat_id]["rarity"]
    if level_one + level_two != len(talents) or (level_one, level_two) not in allowed.get(rarity, set()):
        raise ValueError(f"{rarity} 初始天赋结构不符合图鉴规则")
    return True


def reviewed_inventory(stage: dict):
    from .verification import automatically_verified, policy, VERSION
    if stage.get("status") != "complete":
        raise ValueError("扫描未完成，无法重建库存")
    rows = stage.get("cats", [])
    expected = stage.get("expected_count")
    if not isinstance(expected, int) or expected <= 0 or len(rows) != expected:
        raise ValueError("扫描数量与游戏显示不一致")
    if stage.get('schema_version') == VERSION:
        counts = stage.get('count_evidence', [])
        if (len(counts) != len(stage.get('pages', [])) or not counts or
                any(not item.get('consistent') for item in counts) or stage.get('scan_issues')):
            raise ValueError('各页库存数量证据不完整，请重新识别截图')
        positions = set()
        for page_index, page in enumerate(stage.get('pages', [])):
            visible, overlap = page.get('visible'), page.get('overlap')
            if (type(visible) is not int or type(overlap) is not int or
                    not 0 <= overlap < visible <= 12):
                raise ValueError('扫描页面数量或重叠记录无效')
            positions.update((page_index, slot) for slot in range(overlap, visible))
        actual = [(row.get('page'), row.get('slot')) for row in rows]
        if len(set(actual)) != len(rows) or set(actual) != positions:
            raise ValueError('扫描实例定位重复或页面存在遗漏，请重新扫描')
    result = []
    for index, item in enumerate(rows, start=1):
        automatic = (stage.get('schema_version') == VERSION and policy()['release_validated']
                     and not stage.get('release_blocked') and automatically_verified(item))
        if not item.get("approved") and not automatic:
            raise ValueError(f"第 {index} 只猫尚未人工核对")
        cat_id = item["cat_id"]["value"]
        nickname = item["nickname"]["value"]
        talents = [entry["value"] for entry in item["initial_talents"]]
        validate_record(cat_id, nickname, talents)
        result.append({"instance_id": f"CAT{index:04d}", "cat_id": cat_id,
                       "nickname": nickname, "initial_talent_ids": " + ".join(talents)})
    existing = read_csv(INVENTORY) if INVENTORY.exists() else []
    mapped = stable_instance_ids(result, existing)
    for item, record in zip(rows, mapped):
        item['instance_id'] = record['instance_id']
    return mapped


def stable_instance_ids(scanned, existing, historical_ids=None):
    """Match facts plus nickname, never grid order or a non-unique appearance."""
    def key(row):
        return (row['cat_id'], row['nickname'],
                tuple(sorted(t.strip() for t in row['initial_talent_ids'].split('+') if t.strip())))
    def facts(row):
        value = key(row)
        return value[0], value[2]
    from collections import Counter
    counts = Counter(key(r) for r in scanned)
    if any(n > 1 for n in counts.values()):
        raise ValueError('存在同种、同昵称、同初始天赋的猫，无法确定长期身份；请在游戏中给予不同昵称后重扫')
    old = {}
    for row in existing: old.setdefault(key(row), []).append(row)
    used = set()
    history = set(historical_ids or []) | {r['instance_id'] for r in existing}
    if historical_ids is None:
        for path in INVENTORY.parent.glob(INVENTORY.name+'.backup-*'):
            history.update(r['instance_id'] for r in read_csv(path))
        counter = INVENTORY.with_name('commander_cat_instance_sequence.txt')
        if counter.exists(): history.add('CAT'+counter.read_text().strip())
    highest = max([0]+[int(i[3:]) for i in history if re.fullmatch(r'CAT\d+', i)])
    output=[]
    for row in scanned:
        candidates=old.get(key(row), [])
        if len(candidates)>1: raise ValueError('旧库存有无法区分的重复猫，请先核对实例身份')
        if candidates:
            identity=candidates[0]['instance_id']
        else:
            if any(facts(r)==facts(row) and key(r) not in counts for r in existing):
                raise ValueError('发现昵称变化或同天赋新猫，无法确认是否为旧实例；请先核对游戏昵称与本地库存后重扫')
            highest+=1;identity=f'CAT{highest:04d}'
        if identity in used: raise ValueError('扫描实例身份重复')
        used.add(identity);output.append(dict(row,instance_id=identity))
    return output

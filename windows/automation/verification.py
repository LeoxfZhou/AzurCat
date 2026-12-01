"""Evidence gates shared by live scans, offline replay, and inventory writes."""
from __future__ import annotations

import hashlib
import json
import re
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np

from .recognition import ROOT

VERSION = 4
CONFIG = ROOT / 'automation/resource/recognition_policy.json'


def policy():
    return json.loads(CONFIG.read_text(encoding='utf-8'))


def record_digest(row):
    value = [row['cat_id']['value'], row['nickname']['value'],
             [item['value'] for item in row['initial_talents']], row['page'], row['slot']]
    if row.get('nickname_proof'):value.append(row['nickname_proof'])
    if row.get('position_grid_image'):value.append(row['position_grid_image'])
    if row.get('archived_initial'):value.append(row['archived_initial'])
    if row.get('current_evidence'):value.append(row['current_evidence'])
    if row.get('reuse_initial'):value.append(row['reuse_initial'])
    if row.get('sync_identity'):value.append(row['sync_identity'])
    return hashlib.sha256(json.dumps(value, ensure_ascii=False).encode()).hexdigest()


def normalize_label(text):
    return re.sub(r'[\s·・.。]', '', text).casefold()


def current_talents_are_initial(level, unspent, rule_verified):
    # No reset button alone is insufficient: it can also mean a fixed-route cat
    # or an incomplete page. Require every earned point to remain unused.
    return (isinstance(level, int) and not isinstance(level, bool) and 1 <= level <= 30
            and (level == 1 or (rule_verified and isinstance(unspent, int)
                               and not isinstance(unspent, bool) and unspent == level // 5)))


def exact_talents(recognizer, image, reset):
    roi = (395, 227, 496, 305) if reset else (850, 145, 255, 450)
    lookup = {}
    for key, item in recognizer.talents.items():
        lookup.setdefault(normalize_label(item['name']), []).append(key)
    variants = recognizer.ocr.variants(image, roi)
    readings = []
    raw = []
    positions = {}
    for variant_index, items in enumerate(variants):
        ids = []
        for item in items:
            candidates = lookup.get(normalize_label(item['text']), [])
            if len(candidates) == 1:
                ids.append(candidates[0])
                title_y = item['box'][1] if variant_index == 0 else item['box'][1]/3 + roi[1]
                position = round((title_y - (247 if reset else 168)) / (100 if reset else 101))
                if 0 <= position < 3:
                    positions.setdefault(candidates[0], set()).add(position)
        readings.append(sorted(ids))
        raw.append([item['text'] for item in items])
    winner = max(readings, key=readings.count)
    icons = []
    for talent_id in winner:
        slots = positions.get(talent_id, set())
        icon = {'id': talent_id, 'matched': False}
        if len(slots) == 1:
            slot = next(iter(slots))
            x, y = (413, 248 + slot*100) if reset else (767, 163 + slot*101)
            icon.update(check_talent_icon(image[y:y+64, x:x+64], talent_id, reset))
        icons.append(icon)
    return {'ids': winner, 'consistent': bool(winner) and readings.count(winner) >= 2,
            'readings': readings, 'raw': raw, 'icons': icons,
            'icons_consistent': bool(icons) and all(item['matched'] for item in icons)}


@lru_cache(maxsize=1)
def icon_templates():
    directory = ROOT / 'automation/resource/talent_icons'
    manifest = directory / 'manifest.json'
    result = {}
    if manifest.exists():
        for row in json.loads(manifest.read_text(encoding='utf-8'))['templates']:
            result.setdefault(row['id'], []).append((row['reset'], cv2.imread(str(directory / row['file']))))
    return result


def check_talent_icon(crop, talent_id, reset):
    best = {'matched': False, 'similarity': 0, 'level_similarity': 0}
    for mode, template in icon_templates().get(talent_id, []):
        if template is None or crop.shape != template.shape:
            continue
        search = cv2.copyMakeBorder(crop, 3, 3, 3, 3, cv2.BORDER_REPLICATE)
        result = cv2.matchTemplate(search, template, cv2.TM_SQDIFF_NORMED)
        _, _, (dx, dy), _ = cv2.minMaxLoc(result)
        difference = cv2.absdiff(search[dy:dy+64, dx:dx+64], template)
        similarity = 1 - float(difference.mean()) / 255
        level_similarity = 1 - float(difference[42:64, :22].mean()) / 255
        if similarity > best['similarity']:
            best = {'matched': similarity >= .94 and level_similarity >= .93,
                    'similarity': round(similarity, 4), 'level_similarity': round(level_similarity, 4)}
    return best


def audit_record(recognizer, row, run_dir):
    from .storage import validate_record
    if row.get('reuse_initial'):
        from .sync_inventory import valid_reuse
        issues=[]
        if not valid_reuse(row):issues.append('快速同步的历史初始天赋证据已失效')
        proof=row.get('sync_identity',{})
        path=(run_dir/proof.get('image','')).resolve()
        if (not path.is_relative_to(run_dir.resolve()) or not path.is_file()
                or hashlib.sha256(path.read_bytes()).hexdigest()!=proof.get('sha256')):
            issues.append('快速同步身份截图缺失或发生变化')
        else:
            image=cv2.imread(str(path))
            if proof.get('method')=='detail':
                from .portrait import candidates
                name=recognizer.ocr.nickname(image);species=candidates(image)
                valid=(name.get('consistent') and name['value']==row['nickname']['value'] and len(species)>1
                    and species[0]['value']==row['cat_id']['value'] and species[0]['inliers']>=20
                    and species[0]['inliers']-species[1]['inliers']>=10)
            else:
                item=recognizer.grid_slot(image,row['slot'])
                valid=(item['nickname']['value']==row['nickname']['value'] and item['nickname']['confidence']>=.95
                    and item['cat_id']['value']==row['cat_id']['value'] and item['cat_id']['confidence']>=.5)
            if not valid:issues.append('快速同步身份未能重新确认')
        validate_record(row['cat_id']['value'],row['nickname']['value'],[t['value'] for t in row['initial_talents']])
        row['verification']=dict(version=VERSION,status='blocked' if issues else 'passed',issues=issues,digest=record_digest(row))
        row['needs_review']='；'.join(issues)
        return row['verification']
    config = policy()
    evidence = {}
    issues = []
    def read_image(name):
        path = run_dir / name if name else None
        image = cv2.imread(str(path)) if path and path.is_file() else None
        if image is None:
            raise ValueError('缺少原始截图，需重新扫描')
        return image
    try:
        grid = read_image(row.get('position_grid_image',f"page{row['page']:02d}-grid.png"))
        detail = read_image(row.get('detail_image'))
        x, y, _, _ = row['bounds']
        candidates = recognizer.avatar_candidates(grid, x, y)
        evidence['species_candidates'] = candidates
        if len(candidates) < 2:
            raise ValueError('猫种候选不足')
        best, second = candidates[:2]
        row['cat_id'] = {'value': best['value'], 'confidence': best['score']}
        if best['score'] < config['avatar_min_score'] or best['score'] - second['score'] < config['avatar_min_margin']:
            issues.append('猫种图像匹配不明确')
        from .portrait import candidates as portrait_candidates
        portraits = portrait_candidates(detail)
        evidence['portrait_candidates'] = portraits
        if (len(portraits) < 2 or portraits[0]['value'] != best['value'] or
                portraits[0]['inliers'] < config['portrait_min_inliers'] or
                portraits[0]['inliers'] - portraits[1]['inliers'] < config['portrait_min_margin']):
            issues.append('选中猫的立绘与列表猫种未能交叉确认')
        name_image=detail
        if row.get('nickname_image'):
            proof=row.get('nickname_proof',{})
            if proof.get('image')!=row['nickname_image'] or hashlib.sha256((run_dir/row['nickname_image']).read_bytes()).hexdigest()!=proof.get('sha256'):
                raise ValueError('改名读回证据不完整')
            name_image=read_image(row['nickname_image'])
        nickname = recognizer.ocr.nickname(name_image)
        evidence['nickname'] = nickname
        row['nickname'] = nickname
        if not nickname['consistent']:
            issues.append('详情昵称的多种读取结果不一致')
        rarity = recognizer.ocr.consensus(detail, (35, 559, 121, 66))
        evidence['rarity'] = rarity
        expected = recognizer.species[best['value']]['rarity']
        if not rarity['consistent'] or rarity['value'].upper() != expected:
            issues.append('稀有度未能与猫种交叉确认')
        fixed_path = ROOT / 'game/data/azur_lane/commander_cats/commander_cat_fixed_routes.csv'
        from .recognition import read_csv
        fixed = next((r['talent_ids'].split(' + ') for r in read_csv(fixed_path)
                      if r['cat_id'] == best['value'] and r['level'] == '0'), None)
        if fixed is not None:
            ids = fixed
            evidence['talents'] = {'source': 'fixed_route', 'ids': ids, 'consistent': True}
        else:
            initial_path = row.get('initial_image', '')
            reset = initial_path.endswith('-initial.png')
            image = read_image(initial_path or row.get('talents_image'))
            talents = exact_talents(recognizer, image, reset)
            if reset:
                title = recognizer.ocr.consensus(image, (350, 90, 270, 80))
                source_ok = title['consistent'] and '天赋重置' in title['value']
                talents['source'] = 'reset_preview'
                if row.get('archived_initial'):
                    from .initial_evidence import valid_archive
                    source_ok=source_ok and valid_archive(row,run_dir/initial_path)
                    talents['source']='verified_reset_archive'
                    talents['archive']=row['archived_initial']
            else:
                level = recognizer.ocr.level(detail)
                match = re.fullmatch(r'LV[.]?(\d+)', level['value'].replace(' ', '').upper())
                level_number = int(match[1]) if match and level['consistent'] else None
                points = recognizer.ocr.consensus(image, (1056, 607, 44, 40))
                unspent = int(points['value']) if points['consistent'] and points['value'].isdigit() else None
                source_ok = current_talents_are_initial(level_number, unspent,
                                                       config['unspent_points_rule_verified'])
                talents.update(source='unspent_points', level=level, points=points)
            if not source_ok:
                issues.append('初始天赋来源尚未确认；请显示天赋页及剩余点数')
            if not talents['consistent']:
                issues.append('天赋名称多次精确识别未达成一致')
            if not talents['icons_consistent']:
                issues.append('天赋图标或等级标记未能与名称交叉确认')
            evidence['talents'] = talents
            ids = talents['ids']
        row['initial_talents'] = [{'value': key, 'confidence': 0,
                                  'source': evidence['talents']['source']} for key in ids]
        validate_record(best['value'], nickname['value'], ids)
    except (ValueError, KeyError) as error:
        issues.append(str(error))
    row['evidence'] = evidence
    row['verification'] = {'version': VERSION, 'status': 'blocked' if issues else 'passed',
                           'issues': issues, 'digest': record_digest(row)}
    row['needs_review'] = '；'.join(issues)
    return row['verification']


def automatically_verified(row):
    verification = row.get('verification', {})
    if row.get('reuse_initial'):
        from .sync_inventory import valid_reuse
        if not valid_reuse(row):return False
    return (verification.get('version') == VERSION and verification.get('status') == 'passed'
            and not verification.get('issues') and verification.get('digest') == record_digest(row))


def assistance_for(row):
    issues = row['verification']['issues']
    nickname_issue = any('昵称' in issue for issue in issues)
    species_issue = any('猫种' in issue or '立绘' in issue or '稀有度' in issue for issue in issues)
    if nickname_issue:
        instructions = ('请在猫窝选择此猫，对照详情左下方的完整昵称确认文字，尤其区分数字 1 和字母 l；'
                        '不需要打开更名弹窗或提交改名。')
    elif species_issue:
        instructions = ('请在猫窝选择此猫，保持左侧立绘、稀有度和右侧选中头像完整可见；'
                        '不要点左上角眼睛，也不需要打开天赋页。请提供完整截图以确认猫种。')
    else:
        instructions = ('请在猫窝选择此猫，打开天赋页并滚动到顶部，保留等级、天赋名称、锁标记及剩余点数可见；'
                        '不要使用天赋点或确认重置。')
    return {'scan_key': row['scan_key'], 'issues': issues,
            'image': row.get('detail_image') if nickname_issue or species_issue else row.get('talents_image', row.get('detail_image')),
            'instructions': instructions + '处理后可重新扫描；如只调整了识别资料，可重新识别已有截图。'}


def audit_stage(recognizer, stage, run_dir, reaudit=True):
    for row in stage['cats']:
        verdict = row.get('verification', {})
        if reaudit or verdict.get('version') != VERSION or verdict.get('digest') != record_digest(row):
            audit_record(recognizer, row, run_dir)
    for row in stage['cats']:
        if row.get('archived_initial'):
            matches=[c for c in stage['cats'] if c['cat_id']['value']==row['cat_id']['value']
                     and c['nickname']['value']==row['nickname']['value']]
            if len(matches)!=1:
                row['verification']['status']='blocked'
                row['verification']['issues'].append('历史初始天赋对应的同种同昵称实例不唯一')
                row['needs_review']='；'.join(row['verification']['issues'])
    stage['schema_version'] = VERSION
    stage['verification_summary'] = {'passed': sum(automatically_verified(c) for c in stage['cats']),
                                     'total': len(stage['cats'])}
    stage['assistance'] = [assistance_for(c) for c in stage['cats'] if not automatically_verified(c)]
    # Read the displayed count independently on every saved page. A correct
    # record count alone cannot validate a misread capacity on the first page.
    stage['count_evidence'] = []
    for page in stage.get('pages', []):
        image = cv2.imread(str(run_dir / page['image']))
        readings = []
        if image is not None:
            for variant in recognizer.ocr.variants(image, (705, 540, 105, 75)):
                text = ''.join(item['text'] for item in variant)
                match = re.search(r'(\d+)\s*/\s*(\d+)', text)
                readings.append([int(match[1]), int(match[2])] if match else None)
        target = stage.get('expected_count')
        consistent = len([r for r in readings if r and r[0] == target and r[1] >= r[0]]) >= 2
        stage['count_evidence'].append({'image': page['image'], 'readings': readings,
                                        'consistent': consistent})
    stage['scan_issues'] = ([] if stage['count_evidence'] and
                           all(p['consistent'] for p in stage['count_evidence']) else
                           ['各页游戏库存数量未能交叉确认，请检查猫窝容量显示'])
    if not policy()['release_validated']:
        stage['release_blocked'] = '识别版本尚未完成独立样本和两轮实机验收，自动入库暂未开放'
    else:
        stage.pop('release_blocked', None)
    if stage['scan_issues']:
        stage['release_blocked'] = '；'.join(stage['scan_issues'])
    return stage

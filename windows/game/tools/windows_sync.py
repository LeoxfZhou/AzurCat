"""Windows fleet import, factual inventory export and staged Wiki updates."""
import argparse
import csv
import io
import json
import os
import math
import subprocess
import sys
import uuid
import zipfile
from pathlib import Path
from datetime import datetime, timezone

import fleet_plans as fleets
from local_transaction import atomic_bytes, commit, recover

ROOT = Path(__file__).resolve().parents[2]


def encoded(value):
    return json.dumps(value, ensure_ascii=False, indent=2).encode('utf8')


def definitions(catalog):
    base = catalog.parent/'commander_cats'
    def rows(name):
        with (base/name).open(encoding='utf-8-sig', newline='') as stream:
            return list(csv.DictReader(stream))
    return {r['cat_id'] for r in rows('commander_cats.csv')}, {r['talent_id'] for r in rows('commander_cat_talents.csv')}


def ship_facts(ships):
    return {s['id']:{key:s[key] for key in ('baseId','faction','type','form','groups')} for s in ships}


def validate_transfer(value, catalog_dir, inventory):
    if (value.get('format') != 'game-assistant-fleet-transfer' or
        type(value.get('formatVersion')) is not int or value['formatVersion'] != 1 or
        value.get('ruleVersion') != fleets.RULE_VERSION or
        value.get('fleetRuleVersion') != fleets.FLEET_RULE_VERSION):
        raise ValueError('编队传输版本不兼容，请使用同版 Mac 导出')
    catalog = fleets.read_catalog(catalog_dir)
    document = fleets.validate(value['document'], catalog)
    incoming_ships = value.get('ships', [])
    local = {s['id']:s for s in catalog['ships']}
    refs = {sid for p in document['plans'] for t in p['teams'] for sid in t['slots'] if sid}
    incoming = {s['id']:s for s in incoming_ships}
    if len(incoming) != len(incoming_ships) or set(incoming) != refs:
        raise ValueError('传输文件的舰娘引用清单与编队不一致')
    differences = [sid for sid in refs if incoming[sid] != local.get(sid)]
    if not isinstance(value.get('catalogSha256'), str) or len(value['catalogSha256']) != 64:
        raise ValueError('缺少有效图鉴校验值')
    if differences:
        raise ValueError('引用舰娘资料不一致，请先从 Wiki 更新后重新导出。差异 ID：'+', '.join(sorted(differences)))
    species, talents = definitions(catalog_dir)
    recommendations = value.get('recommendations', {})
    if not isinstance(recommendations, dict): raise ValueError('推荐记录格式错误')
    plans = {p['id']:p for p in document['plans']}
    for pid, entry in recommendations.items():
        if pid not in plans or entry.get('ruleVersion') != fleets.FLEET_RULE_VERSION:
            raise ValueError('推荐引用未知方案或规则版本错误：'+pid)
        if not isinstance(entry.get('planFingerprint'), str) or not isinstance(entry.get('calculatedAt'), str):
            raise ValueError('推荐保存信息缺失')
        used = entry.get('usedCats')
        if not isinstance(used, dict): raise ValueError('推荐缺少实例事实')
        chosen = set(); team_ids = set()
        expected_teams = {t['id'] for t in plans[pid]['teams']}
        same_plan = entry['planFingerprint'] == fleets.fingerprint(plans[pid])
        for team in entry['result']['teams']:
            fleets.clean_string(team.get('id'), '推荐队伍 ID')
            fleets.clean_string(team.get('name'), '推荐队伍名称')
            if type(team.get('complete')) is not bool:
                raise ValueError('推荐完成状态无效')
            if (same_plan and team['id'] not in expected_teams) or team['id'] in team_ids:
                raise ValueError('推荐队伍关联错误')
            team_ids.add(team['id'])
            if not team.get('complete'): continue
            pair = [team['commander'], team['staff']]
            if pair[0]['catId'] == pair[1]['catId']: raise ValueError('同队不能使用同种猫')
            for member in pair:
                key = member['id']; fact = used.get(key)
                if key in chosen or not fact or fact.get('catId') != member['catId']:
                    raise ValueError('推荐实例重复或 usedCats 关联错误：'+key)
                chosen.add(key)
                if member['catId'] not in species or any(t not in talents for t in fact.get('initial', [])):
                    raise ValueError('推荐中有未知猫种或初始天赋：'+key)
                if not isinstance(fact.get('initial'), list) or len(set(fact['initial']))!=len(fact['initial']):
                    raise ValueError('初始天赋列表无效：'+key)
                targets = member.get('targetTalentIds', [])
                if not isinstance(targets, list) or len(targets)>5 or any(t not in talents for t in targets):
                    raise ValueError('推荐中有未知目标天赋：'+key)
                for field in ('name','nickname','grade','target','retained','acquire','upgrades','replacement','flexible'):
                    if not isinstance(member.get(field),str): raise ValueError('推荐展示字段缺失：'+field)
                if type(member.get('points')) is not int or not 0<=member['points']<=6:
                    raise ValueError('推荐培养点数无效')
                if not isinstance(member.get('reasons'),list) or any(not isinstance(x,str) for x in member['reasons']):
                    raise ValueError('推荐依据无效')
                if any(type(member.get(k)) not in (int,float) or not math.isfinite(member[k]) for k in ('talentValue','skillValue')):
                    raise ValueError('推荐分数无效')
        if chosen != set(used) or (same_plan and team_ids != expected_teams):
            raise ValueError('推荐实例或队伍清单不完整')
    saved = fleets.recommendation_status(document, recommendations, inventory)
    return document, saved


def export_inventory(user_file, directory, catalog=None, include_inventory=True, include_fleets=False):
    if type(include_inventory) is not bool or type(include_fleets) is not bool:
        raise ValueError('导出选项必须是布尔值')
    if not (include_inventory or include_fleets):
        raise ValueError('请至少选择一项导出数据')
    files = {}
    count = plan_count = 0
    if include_fleets:
        result_file = user_file.with_name('fleet_recommendations.json')
        with fleets.result_lock(result_file):
            catalog_data = fleets.read_catalog(catalog)
            document, warning = fleets.load(user_file, catalog_data)
            if warning: raise ValueError(warning)
            saved = json.loads(result_file.read_text(encoding='utf8')) if result_file.exists() else {}
            facts = fleets.inventory_facts(user_file.with_name('commander_cat_inventory.csv'))
            transfer = dict(ok=True, format='game-assistant-fleet-transfer', formatVersion=1,
                exportedAt=datetime.now(timezone.utc).isoformat(), ruleVersion=fleets.RULE_VERSION,
                fleetRuleVersion=fleets.FLEET_RULE_VERSION, catalogSha256=fleets.revision(catalog/'catalog.json'),
                document=document, recommendations=fleets.recommendation_status(document, saved, facts),
                ships=[s for s in catalog_data['ships'] if any(s['id'] in t['slots'] for p in document['plans'] for t in p['teams'])])
        files['mac-fleet-plans.json'] = encoded(transfer)
        plan_count = len(document['plans'])
    if include_inventory:
        inventory_files, count = inventory_export_files(user_file)
        files.update(inventory_files)
    folder = Path(directory or ROOT/'exports').expanduser().resolve()/datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    folder.mkdir(parents=True)
    for name, content in files.items():
        atomic_bytes(folder/name, content)
    return dict(ok=True,directory=str(folder),files=list(files),count=count,planCount=plan_count,
                zip=str(folder/'commander_cat_inventory.zip') if include_inventory else None)


def inventory_export_files(user_file):
    source = user_file.with_name('commander_cat_inventory.csv')
    data = source.read_bytes()
    rows = list(csv.reader(io.StringIO(data.decode('utf-8-sig'))))
    if not rows or rows[0] != ['instance_id','cat_id','nickname','initial_talent_ids']:
        raise ValueError('正式库存必须使用四列事实格式')
    if any(len(r) != 4 for r in rows[1:]) or len({r[0] for r in rows[1:]}) != len(rows)-1:
        raise ValueError('库存行或实例 ID 无效')
    import hashlib
    manifest = dict(format_version=2,rule_version=fleets.RULE_VERSION,
                    inventory_sha256=hashlib.sha256(data).hexdigest())
    archive = io.BytesIO()
    with zipfile.ZipFile(archive,'w',zipfile.ZIP_DEFLATED) as z:
        z.writestr(source.name,data); z.writestr('commander_cat_manifest.json',encoded(manifest))
    return {source.name:data, 'commander_cat_manifest.json':encoded(manifest),
            'commander_cat_inventory.zip':archive.getvalue()}, len(rows)-1


def baseline(user_file, catalog):
    return {str(p.resolve()):fleets.revision(p) for p in
            (user_file,user_file.with_name('fleet_recommendations.json'),
             user_file.with_name('commander_cat_inventory.csv'),catalog/'catalog.json')}


def catalog_worker(catalog, user_file, session):
    import fleet_catalog
    status = session/'catalog-status.json'
    stage = session/('wiki-'+uuid.uuid4().hex)
    try:
        old = fleets.read_catalog(catalog)
        initial = baseline(user_file,catalog)
        def progress(message):
            atomic_bytes(status,encoded(dict(ok=True,status='running',progress=message)))
        summary = fleet_catalog.build(stage, progress=progress)
        new = fleets.read_catalog(stage)
        # All records must be selectable and complete before publication.
        for ship in new['ships']:
            if not ship.get('faction') or not ship.get('type') or not ship.get('groups'):
                raise ValueError('Wiki 条目不完整：'+ship.get('id','未知'))
        document, warning = fleets.load(user_file, old)
        if warning: raise ValueError(warning)
        fleets.validate(document,new)
        before = {s['id']:s for s in old['ships']}; after = {s['id']:s for s in new['ships']}
        preview = dict(ok=True,status='ready',stage=str(stage),baseline=initial,
                       added=sorted(after.keys()-before.keys()),removed=sorted(before.keys()-after.keys()),
                       changed=sorted(k for k in before.keys() & after.keys() if before[k]!=after[k]),
                       missingPortraits=[p['id'] for p in new['portraits'] if p['status']!='cached'],
                       summary=summary,catalogDate=new['fetchedAt'])
        atomic_bytes(status,encoded(preview))
    except Exception as error:
        atomic_bytes(status,encoded(dict(ok=False,status='failed',error=str(error))))


def run(action, request, catalog, user_file, session):
    session.mkdir(parents=True,exist_ok=True)
    result_file = user_file.with_name('fleet_recommendations.json')
    with fleets.result_lock(result_file): recover(user_file.parent)
    if action == 'inventory-export':
        return export_inventory(user_file, request.get('directory',''), catalog,
                                request.get('includeInventory',True), request.get('includeFleets',False))
    if action == 'catalog-status':
        p=session/'catalog-status.json'
        value=json.loads(p.read_text(encoding='utf8')) if p.exists() else dict(ok=True,status='idle')
        value['currentCatalogDate']=fleets.read_catalog(catalog).get('fetchedAt')
        return value
    if action == 'catalog-start':
        old=run('catalog-status',{},catalog,user_file,session)
        if old.get('status')=='running': return old
        atomic_bytes(session/'catalog-status.json',encoded(dict(ok=True,status='running')))
        subprocess.Popen([sys.executable,'-X','utf8',str(Path(__file__).resolve()),'catalog-worker',
            '--catalog',str(catalog),'--user-file',str(user_file),'--session',str(session)],
            stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
        return dict(ok=True,status='running')
    if action == 'import-preview':
        inventory=fleets.inventory_facts(user_file.with_name('commander_cat_inventory.csv'))
        document,saved=validate_transfer(request['transfer'],catalog,inventory)
        pending=dict(id=uuid.uuid4().hex,document=document,recommendations=saved,
                     baseline=baseline(user_file,catalog))
        atomic_bytes(session/'import-preview.json',encoded(pending))
        old,warning=fleets.load(user_file,fleets.read_catalog(catalog))
        if warning: raise ValueError(warning)
        oldids={p['id'] for p in old['plans']}; newids={p['id'] for p in document['plans']}
        return dict(ok=True,previewId=pending['id'],plans=len(document['plans']),
                    added=sorted(newids-oldids),removed=sorted(oldids-newids),
                    updated=sorted(newids & oldids),stale=[k for k,v in saved.items() if v['stale']],
                    catalogWarning=('两端图鉴整体校验值不同，但本次引用舰娘的全部字段按稳定 ID 核对一致；确认后导入，不替换本地图鉴。'
                        if request['transfer']['catalogSha256'] != fleets.revision(catalog/'catalog.json') else ''))
    if action in ('import-apply','catalog-apply'):
        p=session/('import-preview.json' if action=='import-apply' else 'catalog-status.json')
        pending=json.loads(p.read_text(encoding='utf8'))
        with fleets.result_lock(result_file):
            if pending['baseline'] != baseline(user_file,catalog): raise ValueError('预览后数据已变化，请重新预览')
            if action=='import-apply':
                if request.get('previewId')!=pending['id']: raise ValueError('导入预览已失效')
                changes={user_file:encoded(pending['document']),result_file:encoded(pending['recommendations'])}
            else:
                if pending.get('status')!='ready': raise ValueError('没有可应用的 Wiki 预览')
                stage=Path(pending['stage'])
                if not stage.resolve().is_relative_to(session.resolve()): raise ValueError('暂存路径无效')
                old=fleets.read_catalog(catalog); new=fleets.read_catalog(stage)
                document,warning=fleets.load(user_file,old)
                if warning: raise ValueError(warning)
                fleets.validate(document,new)
                saved=json.loads(result_file.read_text(encoding='utf8')) if result_file.exists() else {}
                oldfacts=ship_facts(old['ships']);newfacts=ship_facts(new['ships'])
                for plan in document['plans']:
                    if plan['id'] in saved and any(oldfacts.get(s)!=newfacts.get(s) for t in plan['teams'] for s in t['slots'] if s):
                        saved[plan['id']]['catalogStale']=True
                changes={catalog/'catalog.json':(stage/'catalog.json').read_bytes(),result_file:encoded(saved)}
                for portrait in (stage/'portraits').glob('*'):
                    changes[catalog/'portraits'/portrait.name]=portrait.read_bytes()
            backup=commit(user_file.parent,changes)
        p.unlink()
        return dict(ok=True,backup=backup)
    raise ValueError('未知同步操作')


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('action'); parser.add_argument('--catalog',type=Path,required=True)
    parser.add_argument('--user-file',type=Path,required=True);parser.add_argument('--session',type=Path)
    parser.add_argument('--input',type=Path);parser.add_argument('--team-output');parser.add_argument('--computed-result')
    args=parser.parse_args();session=args.session or args.input.parent
    if args.action=='catalog-worker':
        catalog_worker(args.catalog,args.user_file,session);return dict(ok=True)
    request=json.loads(args.input.read_text(encoding='utf8')) if args.input else {}
    return run(args.action,request,args.catalog,args.user_file,session)


if __name__=='__main__':
    try: print(json.dumps(main(),ensure_ascii=False))
    except Exception as error:
        print(json.dumps(dict(ok=False,error=str(error)),ensure_ascii=False));sys.exit(1)

"""Strict Wiki fact import. Existing IDs and rating rules are never rewritten."""
import csv
import io
import re
import json

NEW_SPECIES={'奥拉夫喵':('olaf','Olaf'),'亚历山大喵':('alexander','Alexander')}
NEW_TALENTS={
    '勇战之帜':('fixed_courage_banner','fixed_courage_banner',1,'fixed'),
    '紧固坚阵':('fixed_fortified_formation','fixed_fortified_formation',1,'fixed'),
    '操舵手·先锋':('helm_vanguard_1','helm_vanguard',1,'normal'),
    '熟练舵手·先锋':('helm_vanguard_2','helm_vanguard',2,'normal'),
    '航海长·先锋':('helm_vanguard_3','helm_vanguard',3,'normal'),
    '海况观测·入门':('sea_observation_1','sea_observation',1,'normal'),
    '海况观测·精锐':('sea_observation_2','sea_observation',2,'normal'),
}

def csv_bytes(rows):
    out=io.StringIO(newline='');writer=csv.DictWriter(out,fieldnames=list(rows[0]))
    writer.writeheader();writer.writerows(rows);return out.getvalue().encode('utf-8')

def validate(cats,talents,routes):
    cat_ids=[r['cat_id'] for r in cats];talent_ids=[r['talent_id'] for r in talents]
    if not cats or len(set(cat_ids))!=len(cat_ids) or len(set(talent_ids))!=len(talent_ids):
        raise ValueError('资料为空或规范ID重复')
    for row in cats:
        if not re.fullmatch(r'[a-z][a-z0-9_]*',row['cat_id']) or not row['name'] or row['rarity'] not in ('R','SR','SSR'):
            raise ValueError('猫种核心字段不完整')
    for key in {r['cat_id'] for r in routes}:
        nodes=[r for r in routes if r['cat_id']==key]
        if key not in cat_ids or sorted(int(r['level']) for r in nodes)!=[0,5,10,15,20,25,30]:
            raise ValueError('固定成长表等级不完整：'+key)
        for row in nodes:
            ids=row['talent_ids'].split(' + ')
            if len(ids)>5 or len(set(ids))!=len(ids) or not set(ids)<=set(talent_ids):raise ValueError('固定成长天赋引用异常：'+key)

def fixed_routes(text,name,talent_ids):
    marker=re.search(r'\|rowspan=7\|[^\n]*\[\[(?:文件|File):'+re.escape(name)+r'头像\.png[^\n]*',text)
    if not marker:raise ValueError(name+'缺少完整固定成长表')
    block=text[marker.start():].split('|}',1)[0].split('|rowspan=7|',2)
    block=block[1] if len(block)>1 else block[0]
    result=[]
    for line in block.splitlines():
        if '||' not in line:continue
        level=0 if '初始' in line else None
        match=re.search(r'Lv\.(\d+)',line)
        if match:level=int(match[1])
        if level is None:continue
        labels=re.findall(r'\[\[(?:File|文件):[^\]]+\]\]\s*([^|\n]+)',line)
        labels=[label.strip() for label in labels if label.strip() in talent_ids]
        expected=2+(level>=10)+(level>=20)+(level>=30)
        if len(labels)!=expected:raise ValueError(f'{name} Lv.{level} 天赋缺失或存在未知名称')
        ids=[talent_ids[label] for label in labels]
        if len(set(ids))!=len(ids):raise ValueError(name+'固定天赋重复')
        result.append(dict(cat_id=NEW_SPECIES[name][0],level=str(level),talent_ids=' + '.join(ids),description='WIKI固定成长'))
    if [int(r['level']) for r in result]!=[0,5,10,15,20,25,30]:raise ValueError(name+'成长等级不完整')
    return result

def supplement(api,data,source_text):
    def read(name):
        with (data/name).open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
    cats=read('commander_cats.csv');talents=read('commander_cat_talents.csv');routes=read('commander_cat_fixed_routes.csv')
    known={r['name'] for r in cats};sources=[];added=[]
    previous=data/'wiki_sources.json'
    if previous.exists():sources=json.loads(previous.read_text(encoding='utf-8')).get('species',[])
    missing=[name for name in NEW_SPECIES if name not in known]
    if missing:
        names={r['name']:r['talent_id'] for r in talents}
        for name,(key,family,level,kind) in NEW_TALENTS.items():
            if name in names:continue
            if name not in source_text:raise ValueError('WIKI缺少天赋：'+name)
            row={field:'' for field in talents[0]}
            row.update(talent_id=key,family_id=family,name=name,level=str(level),kind=kind)
            # Preserve the actual CSV schema for description/aliases.
            effect=re.search(r'\]\]\s*'+re.escape(name)+r'\s*\|\|\s*([^|\n]+)',source_text)
            if not effect:raise ValueError('WIKI缺少天赋效果：'+name)
            desc=effect[1].strip()
            row['effect']=desc
            row={field:row.get(field,'') for field in talents[0]}
            talents.append(row);names[name]=key
        for name in missing:
            parsed=api(dict(action='parse',page=name,prop='wikitext',format='json'))['parse']
            text=parsed['wikitext']['*']
            fields=dict(re.findall(r'^\|([^=\n]+)=([^\n]*)',text,re.M))
            if fields.get('固定天赋指挥喵')!='是':raise ValueError(name+'固定成长类型未确认')
            for field in ['稀有度','阵营','技能lv1效果','技能lv2效果','技能lv3效果']:
                if not fields.get(field):raise ValueError(name+'缺少'+field)
            key,english=NEW_SPECIES[name];row={field:'' for field in cats[0]}
            row.update(cat_id=key,name=name,english_name=english,faction=fields['阵营'],rarity=fields['稀有度'],
                commander_cat_review='固定成长，按等级解锁；无需洗猫',source_images='WIKI API')
            for lv in range(1,4):row[f'skill_lv{lv}_bonus']=fields[f'技能lv{lv}效果']
            cats.append(row);routes.extend(fixed_routes(source_text,name,names));added.append(name)
            sources.append(dict(name=name,pageid=parsed['pageid'],revision=parsed.get('revid'),wikitext=text))
    discovered=set(re.findall(r'(?:文件|File):([^|\]\n]+喵)头像\.png',source_text))
    unsupported=sorted(discovered-{r['name'] for r in cats})
    return cats,talents,routes,added,unsupported,sources

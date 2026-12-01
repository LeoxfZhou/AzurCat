"""Deterministic task decisions. Never controls a device or writes inventory."""
from copy import deepcopy

TASKS = {'lock': '同步锁定', 'lodge': '整理猫窝', 'feed': '陪玩培养',
         'talent': '天赋培养与重置', 'scan': '完整扫描并改名', 'graduate': '毕业昵称'}
GRADES = ('S', 'A', 'B', 'C', '备')
DEFAULTS = dict(version=2, enabled=[], lock_grades=['S','A','B'],
                feed_extra_grades=[],feed_extra_ids=[],talent_extra_grades=[],talent_extra_ids=[],
                lodge_fill=True,scan_graduate=True,material_grades=['C','备'],
                same_species_only=True,skill_after_max=True,prefer_low_level=True,
                min_coins=100000,reset_enabled=False)


def settings(value):
    if not isinstance(value,dict): raise ValueError('任务设置格式错误')
    value=deepcopy(value)
    if type(value.get('version')) is int and value.get('version')==1:
        extra=value.pop('extra_grades',[]);ids=value.pop('extra_ids',[])
        feed=value.pop('feed_extra',False);value.pop('plan_id',None)
        value.update(version=2,talent_extra_grades=extra,talent_extra_ids=ids,
                     feed_extra_grades=extra if feed else [],feed_extra_ids=ids if feed else [])
        value['enabled']=[x for x in value.get('enabled',[]) if x!='graduate']
    result=deepcopy(DEFAULTS)
    if set(value)-set(result): raise ValueError('未知任务设置')
    result.update(value)
    if type(result['version']) is not int or result['version']!=2: raise ValueError('不支持的任务设置版本')
    for key,allowed in [('enabled',('scan','lock','lodge','feed','talent')),('lock_grades',GRADES),
                        ('feed_extra_grades',GRADES),('talent_extra_grades',GRADES),('material_grades',('B','C','备'))]:
        items=result[key]
        if not isinstance(items,list) or any(x not in allowed for x in items) or len(set(items))!=len(items):
            raise ValueError('选项无效：'+key)
    for key in ('same_species_only','skill_after_max','prefer_low_level','reset_enabled','lodge_fill','scan_graduate'):
        if type(result[key]) is not bool: raise ValueError('开关无效：'+key)
    coins=result['min_coins']
    if coins is not None and (type(coins) is not int or not 0<=coins<=999999999):
        raise ValueError('最低保留金币必须为非负整数')
    for key in ('feed_extra_ids','talent_extra_ids'):
        if not isinstance(result[key],list) or any(not isinstance(x,str) for x in result[key]):raise ValueError('指定猫格式错误')
    return result


def execution_order(enabled):
    """Train/feed before lodging; checkbox order is not execution order."""
    return [task for task in ('scan','lock','feed','talent','lodge') if task in enabled]


def targets_and_protection(cats, fleet_document, recommendations, config):
    lookup={c['id']:c for c in cats};selected=[];protected=set();routes={};priorities={}
    entries=[]
    for plan in fleet_document['plans']:
        if not plan['teams']:continue
        rec=recommendations.get(plan['id'])
        if not rec or rec.get('stale'):raise ValueError('方案「'+plan['name']+'」推荐缺失或已过期，请先重新推荐所有方案')
        ranks={t['id']:t['priority'] for t in plan['teams']}
        for team in rec['result']['teams']:
            if not team.get('complete'):raise ValueError('编队推荐不完整：'+team['name'])
            entries.append((ranks[team['id']],plan['id'],team['id'],team))
    for priority,_,_,team in sorted(entries,key=lambda x:x[:3]):
        for role in ('commander','staff'):
            member=team[role];key=member['id'];target=member['targetTalentIds']
            if key not in lookup:raise ValueError('编队猫已不在库存：'+key)
            protected.add(key)
            if key in routes and set(routes[key])!=set(target):
                reason='同优先级路线冲突' if priorities[key]==priority else '低优先级推荐尚未使用统一路线'
                raise ValueError(reason+'：'+key+'；请调整优先级并重新推荐所有方案')
            if key not in selected:selected.append(key);routes[key]=target;priorities[key]=priority
    protected.update(c['id'] for c in cats if c.get('fixed') or c['grade'] in config['lock_grades'])
    return selected,protected,routes,selected.copy()


def task_targets(cats,selected,config,task):
    ordered=sorted(cats,key=lambda c:(GRADES.index(c['grade']) if c['grade'] in GRADES else -1,c['id']))
    if task=='graduate':return selected+[c['id'] for c in ordered if c['id'] not in selected]
    if task=='lodge':extra=ordered if config['lodge_fill'] else []
    elif task in ('feed','talent'):
        ids=config[task+'_extra_ids']
        if set(ids)-{c['id'] for c in cats}:raise ValueError('指定猫已不在库存')
        extra=[c for c in ordered if c['grade'] in config[task+'_extra_grades'] or c['id'] in ids]
    else:extra=[]
    return selected+[c['id'] for c in extra if c['id'] not in selected]


def lodge_plan(targets, facts):
    for key in targets:
        if type(facts.get(key,{}).get('level')) is not int: raise ValueError('缺少可靠等级：'+key)
    return [key for key in targets if facts[key]['level']<30][:8]


def feeding_plan(cats, targets, selected, protected, facts, config):
    lookup={c['id']:c for c in cats}; output=[]
    for target in targets:
        fact=facts.get(target,{})
        if type(fact.get('level')) is not int or type(fact.get('skill_level')) is not int:
            raise ValueError('缺少可靠等级或技能等级：'+target)
        skill_only=fact['level']>=30
        if skill_only and (not config['skill_after_max'] or fact['skill_level']>=3): continue
        candidates=[]
        for cat in cats:
            key=cat['id']; item=facts.get(key,{})
            if key in protected or key in targets or cat['grade'] not in config['material_grades']: continue
            if type(item.get('locked')) is not bool or type(item.get('level')) is not int:
                raise ValueError('缺少素材锁定状态或等级：'+key)
            if item['locked']: continue
            same=cat['cat_id']==lookup[target]['cat_id']
            if (config['same_species_only'] or skill_only) and not same: continue
            candidates.append((not same,item['level'] if config['prefer_low_level'] else 0,key))
        materials=[x[2] for x in sorted(candidates)]
        if materials:
            # These are authorized candidate pools. The runner consumes each
            # instance at most once and stops feeding a target at its cap.
            output.append(dict(target=target,materials=materials,skill_only=skill_only))
    return output


def chains(ids, talents):
    result={}
    for key in ids:
        if key not in talents: raise ValueError('未知天赋：'+key)
        t=talents[key]; family=t['family_id']
        if family not in result or int(t['level'])>int(talents[result[family]]['level']): result[family]=key
    return result


def graduated(current, target, talents):
    have=chains(current,talents); wanted=chains(target,talents)
    return bool(wanted) and all(f in have and int(talents[have[f]]['level'])>=int(talents[k]['level']) for f,k in wanted.items())


def choose_talent(current, offered, target, talents):
    have=chains(current,talents); wanted=chains(target,talents)
    if len(have)>5 or len(wanted)>5: raise ValueError('天赋成长链超过五槽')
    unwanted=sorted((key for family,key in have.items() if family not in wanted),
                     key=lambda k:(talents[k]['kind']!='normal',int(talents[k]['level']),k))
    for key in offered:
        t=talents[key]; family=t['family_id']
        if family not in wanted: continue
        level=int(t['level']); now=int(talents[have[family]]['level']) if family in have else 0
        if level!=now+1 or level>int(talents[wanted[family]]['level']): continue
        replacement=unwanted[0] if family not in have and len(have)==5 and unwanted else None
        if family not in have and len(have)==5 and replacement is None: continue
        return dict(talent_id=key,replacement=replacement)
    return None


def may_reset(balance, cost, floor, available):
    if floor is None: raise ValueError('请填写最低保留金币；未填写禁止重置')
    if any(type(v) is not int or v<0 for v in (balance,cost,floor)) or cost==0:
        raise ValueError('金币余额或重置费用未可靠识别')
    return available is True and balance-cost>=floor


def graduation_name(current):
    name=current if current.endswith('成') else current+'成'
    if len(name)>8: raise ValueError('毕业昵称可能过长，暂停并请用户决定命名方式')
    return name

"""Read-only live API regression; preview POST computes but never saves inventory."""
import csv
import io
import json
import sys
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.parse import urlencode

root = Path(__file__).resolve().parents[2]
base = sys.argv[1].rstrip('/')
paths = [root/'user_data/azur_lane'/n for n in ('commander_cat_inventory.csv','commander_cat_settings.csv')]
before = [p.read_bytes() for p in paths]
state = json.load(urlopen(base+'/api/commander-cats/snapshot', timeout=60))
talents = {t['id']: t for t in state['trainingTalents']}
cats = {c['id']: c for c in state['inventory']}

def check(plan):
    for key in ('targetTalentIds','retainedTalentIds','acquireTalentIds','replacementTalentIds','flexibleInitialTalentIds','priorityTalentIds'):
        assert all(i in talents for i in plan[key]), key
    assert not set(plan['replacementTalentIds']) & set(plan['priorityTalentIds'])
    if not plan['fixedGrowth']:
        assert plan['requiredPoints'] == len(plan['acquireTalentIds']) + sum(a['requiredPoints'] for a in plan['upgradeActions'])
    for a in plan['upgradeActions']:
        assert len(a['pathTalentIds']) == a['requiredPoints']+1
        assert [talents[i]['level'] for i in a['pathTalentIds']] == list(range(talents[a['pathTalentIds'][0]]['level'],talents[a['pathTalentIds'][-1]]['level']+1))
    if plan['reachable']:
        assert plan['requiredPoints'] <= 6
        assert len({talents[i]['family'] for i in plan['targetTalentIds']}) <= 5

for cat in cats.values():
    check(cat['trainingPlan']); check(cat['practicalTrainingPlan'])
members = 0
def visit(value):
    global members
    if isinstance(value,dict):
        if 'trainingPlan' in value:
            check(value['trainingPlan']); members += 1
        for child in value.values(): visit(child)
    elif isinstance(value,list):
        for child in value:visit(child)
visit(state['fleetPlan'])
assert members > 0
for id in ('CAT0002','CAT0050'):
    cat = cats[id]
    req = Request(base+'/api/commander-cats/preview', data=urlencode(dict(id=id,cat_id=cat['catId'],talents=','.join(cat['initialIds']))).encode(), headers={'X-Azur-Token':state['token'],'Content-Type':'application/x-www-form-urlencoded'})
    preview = json.load(urlopen(req,timeout=30))
    assert preview['trainingPlan'] == cat['trainingPlan']
    assert preview['practicalTrainingPlan'] == cat['practicalTrainingPlan']
assert [p.read_bytes() for p in paths] == before
rows = list(csv.reader(io.StringIO(before[0].decode('utf-8'))))
assert rows[0] == ['instance_id','cat_id','nickname','initial_talent_ids']
assert len(rows)-1 == len(cats)
print(f'API training plans passed: {len(cats)} cats, {members} fleet members, two previews; CSV/settings unchanged.')

"""Compare scan output with separately transcribed screenshot annotations."""
import argparse
import csv
import json
from pathlib import Path

from .recognition import ROOT, TALENTS, SPECIES, read_csv
from .verification import normalize_label, automatically_verified
from .storage import safe_write_json

ANNOTATIONS = ROOT / 'automation/resource/annotated_inventory.tsv'


def annotations():
    definitions = {normalize_label(r['name']): r['talent_id'] for r in read_csv(TALENTS)}
    species = {r['cat_id']: r for r in read_csv(SPECIES)}
    fixed = {r['cat_id']: r['talent_ids'].split(' + ') for r in read_csv(
        ROOT / 'game/data/azur_lane/commander_cats/commander_cat_fixed_routes.csv') if r['level'] == '0'}
    with ANNOTATIONS.open(encoding='utf-8', newline='') as stream:
        rows = list(csv.DictReader(stream, delimiter='\t'))
    for row in rows:
        row['initial_talents'] = (fixed[row['cat_id']] if row['talent_names'] == 'FIXED' else
            [definitions[normalize_label(name)] for name in row['talent_names'].split(';')])
        row['rarity'] = species[row['cat_id']]['rarity']
    return rows


def evaluate(stage):
    expected = annotations()
    counts = dict.fromkeys(('cat_id', 'nickname', 'rarity', 'initial_talents'), 0)
    mismatches = []
    false_accepts = []
    for index, (gold, row) in enumerate(zip(expected, stage['cats']), 1):
        actual = {'cat_id': row['cat_id']['value'], 'nickname': row['nickname']['value'],
                  'rarity': row.get('evidence', {}).get('rarity', row.get('rarity', {})).get('value', '').upper(),
                  'initial_talents': sorted(t['value'] for t in row['initial_talents'])}
        bad = []
        for field in counts:
            target = sorted(gold[field]) if field == 'initial_talents' else gold[field]
            if actual[field] == target:
                counts[field] += 1
            else:
                bad.append({'field': field, 'expected': target, 'actual': actual[field]})
        if bad:
            mismatches.append({'index': index, 'fields': bad})
            if automatically_verified(row):
                false_accepts.append(index)
    missing_indices = list(range(len(stage['cats']) + 1, len(expected) + 1))
    extra_indices = list(range(len(expected) + 1, len(stage['cats']) + 1))
    false_accepts.extend(index for index in extra_indices
                         if automatically_verified(stage['cats'][index - 1]))
    return {'run_id': stage['run_id'], 'expected_count': len(expected), 'actual_count': len(stage['cats']),
            'missing_indices': missing_indices, 'extra_indices': extra_indices,
            'benchmark_passed': stage.get('status') == 'complete' and not (
                mismatches or missing_indices or extra_indices),
            'correct_fields': counts, 'auto_passed': sum(automatically_verified(r) for r in stage['cats']),
            'false_accept_indices': false_accepts, 'mismatches': mismatches,
            'annotation_source': 'Local annotated_inventory.tsv and catalog fixed talents',
            'note': 'Historical run is development data; later captures are separate runs of the same inventory, not new cat species coverage.'}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('scan', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    result = evaluate(json.loads(args.scan.read_text(encoding='utf-8')))
    safe_write_json(args.output, result)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()

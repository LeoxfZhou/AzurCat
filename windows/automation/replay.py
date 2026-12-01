"""Replay saved images without devices or changes to the inventory/source run."""
import argparse
import copy
import json
from pathlib import Path

from .recognition import Recognizer
from .storage import safe_write_json
from .verification import audit_stage


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('run', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.output.resolve() == (args.run / 'scan.json').resolve():
        parser.error('Replay output must not replace the source scan')
    stage = copy.deepcopy(json.loads((args.run / 'scan.json').read_text(encoding='utf-8')))
    if stage.get('status') != 'complete':
        parser.error('Replay requires a completed scan; resume capture before auditing the full inventory')
    if not stage.get('expected_count') or len(stage.get('cats', [])) != stage['expected_count']:
        parser.error('Replay requires a complete inventory with matching expected count')
    stage.pop('applied', None)
    for row in stage['cats']:
        row['approved'] = False
    audit_stage(Recognizer(), stage, args.run)
    safe_write_json(args.output, stage)
    print(json.dumps(stage['verification_summary']))


if __name__ == '__main__':
    main()

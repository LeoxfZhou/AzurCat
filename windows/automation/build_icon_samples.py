"""Build development templates from visually annotated talent rows."""
import hashlib
import json

import cv2

from .benchmark import annotations
from .recognition import ROOT
from .storage import safe_write_json


def main():
    import argparse
    from pathlib import Path
    parser = argparse.ArgumentParser()
    parser.add_argument('run', type=Path, help='Directory containing scan.json and annotated screenshots')
    run = parser.parse_args().run.resolve()
    stage = json.loads((run / 'scan.json').read_text(encoding='utf-8'))
    output = ROOT / 'automation/resource/talent_icons'
    output.mkdir(exist_ok=True)
    records = []
    seen = set()
    for gold, row in zip(annotations(), stage['cats']):
        if gold['talent_names'] == 'FIXED':
            continue
        name = row.get('initial_image') or row.get('talents_image')
        reset = name.endswith('-initial.png')
        image = cv2.imread(str(run / name))
        for index, talent_id in enumerate(gold['initial_talents']):
            key = (talent_id, reset)
            if key in seen:
                continue
            seen.add(key)
            x, y = (413, 248 + index*100) if reset else (767, 163 + index*101)
            filename = f'{talent_id}-{int(reset)}.png'
            cv2.imwrite(str(output / filename), image[y:y+64, x:x+64])
            records.append({'id': talent_id, 'reset': reset, 'file': filename,
                            'source_image': str((run/name).relative_to(ROOT)),
                            'source_sha256': hashlib.sha256((run/name).read_bytes()).hexdigest(),
                            'source_annotation_index': int(gold['index'])})
    safe_write_json(output / 'manifest.json', {'templates': records, 'purpose': 'development_templates'})
    print(f'{len(records)} annotated icon templates')


if __name__ == '__main__':
    main()

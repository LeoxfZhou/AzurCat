"""Create contact sheets for visual annotation, never recognition ground truth."""
import argparse
import json
from pathlib import Path

import cv2
import numpy as np


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('run', type=Path)
    args = parser.parse_args()
    stage = json.loads((args.run / 'scan.json').read_text(encoding='utf-8'))
    output = args.run / 'annotation-sheets'
    output.mkdir(exist_ok=True)
    for start in range(0, len(stage['cats']), 9):
        sheet = np.full((3*440, 3*510, 3), 255, np.uint8)
        for offset, row in enumerate(stage['cats'][start:start+9]):
            card = np.full((440, 510, 3), 255, np.uint8)
            cv2.putText(card, f"{start+offset+1:02d} candidate: {row['cat_id']['value']}", (8, 20),
                        cv2.FONT_HERSHEY_SIMPLEX, .55, (0, 0, 0), 1)
            detail = cv2.imread(str(args.run / row['detail_image']))
            card[30:108, 0:450] = detail[556:634, 0:450]
            x, y, _, _ = row['bounds']
            grid = cv2.imread(str(args.run / f"page{row['page']:02d}-grid.png"))
            card[115:225, 0:114] = grid[y:y+110, x:x+114]
            source = row.get('initial_image') or row.get('talents_image')
            if source:
                image = cv2.imread(str(args.run / source))
                if source.endswith('-initial.png'):
                    card[130:435, 10:506] = image[227:532, 395:891]
                else:
                    card[115:425, 120:501] = cv2.resize(image[145:560, 750:1260], (381, 310))
            cv2.rectangle(card, (0, 0), (509, 439), (100, 100, 100), 1)
            yy, xx = (offset//3)*440, (offset%3)*510
            sheet[yy:yy+440, xx:xx+510] = card
        cv2.imwrite(str(output / f'{start+1:02d}-{min(start+9,len(stage["cats"])):02d}.png'), sheet)


if __name__ == '__main__':
    main()

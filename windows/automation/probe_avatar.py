import argparse
from pathlib import Path
import cv2
import numpy as np

root = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser()
parser.add_argument('screenshot', type=Path)
image_path = parser.parse_args().screenshot
screen = cv2.imread(str(image_path))
assets = root / 'game/data/azur_lane/assets/commander_cats'
for x, y in [(735, 143), (860, 143), (990, 143), (1118, 143)]:
    crop = screen[y:y+85, x:x+88]
    hits=[]
    for path in assets.glob('*.png'):
        icon=cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
        icon=cv2.resize(icon, (88,85))
        mask=(icon[:,:,3]>100)
        # Ignore the lower part where level/nickname badges overlap.
        mask[65:,:]=False
        diff=np.abs(crop.astype(np.float32)-icon[:,:,:3].astype(np.float32))
        score=1-float(diff[mask].mean())/255
        hits.append((round(score,3),path.stem))
    print(x,y,sorted(hits,reverse=True)[:5])

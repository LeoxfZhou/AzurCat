"""Independent selected-character check, using ORB features and RANSAC inliers."""
from functools import lru_cache
import json
from pathlib import Path

import cv2
import numpy as np

from .recognition import ROOT

DIRECTORY = ROOT / 'automation/resource/portraits'


def require_known(image):
    """Reject unknown portraits before selecting a species-specific workflow."""
    from .verification import policy
    scores = candidates(image)
    limits = policy()
    if (len(scores) < 2 or scores[0]['inliers'] < limits['portrait_min_inliers']
            or scores[0]['inliers'] - scores[1]['inliers'] < limits['portrait_min_margin']):
        raise ValueError('详情立绘无法确认已知猫种，可能是尚未收录的新猫；已保留截图，禁止套用其他猫的天赋规则')
    return scores[0]['value']


def references():
    fingerprint=tuple(sorted((str(p),p.stat().st_mtime_ns,p.stat().st_size) for p in DIRECTORY.glob('*.png')))
    return _references(fingerprint)


@lru_cache(maxsize=1)
def _references(fingerprint):
    orb = cv2.ORB_create(nfeatures=1200)
    result = {}
    if not DIRECTORY.exists():
        return result
    for filename,_,_ in fingerprint:
        path=Path(filename)
        image = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
        if image is not None:
            result[path.stem] = orb.detectAndCompute(image, None)
    return result


def candidates(image):
    gray = cv2.cvtColor(image[100:525, 150:660], cv2.COLOR_BGR2GRAY)
    keypoints, descriptors = cv2.ORB_create(nfeatures=1200).detectAndCompute(gray, None)
    if descriptors is None:
        return []
    matcher = cv2.BFMatcher(cv2.NORM_HAMMING)
    scores = []
    for cat_id, (reference_points, reference_descriptors) in references().items():
        if reference_descriptors is None:
            continue
        matches = matcher.knnMatch(reference_descriptors, descriptors, k=2)
        good = [pair[0] for pair in matches if len(pair) == 2 and pair[0].distance < .7*pair[1].distance]
        count = 0
        if len(good) >= 8:
            source = np.float32([reference_points[m.queryIdx].pt for m in good])
            target = np.float32([keypoints[m.trainIdx].pt for m in good])
            _, mask = cv2.findHomography(source, target, cv2.RANSAC, 3.0)
            count = int(mask.sum()) if mask is not None else 0
        scores.append({'value': cat_id, 'inliers': count})
    return sorted(scores, key=lambda row: row['inliers'], reverse=True)[:3]


def build():
    from .benchmark import annotations
    from .storage import safe_write_json
    import argparse
    from pathlib import Path
    parser = argparse.ArgumentParser()
    parser.add_argument('run', type=Path, help='Directory containing scan.json and annotated screenshots')
    run = parser.parse_args().run.resolve()
    stage = json.loads((run/'scan.json').read_text(encoding='utf-8'))
    DIRECTORY.mkdir(exist_ok=True)
    seen = set()
    manifest = []
    for gold, row in zip(annotations(), stage['cats']):
        cat_id = gold['cat_id']
        if cat_id in seen:
            continue
        seen.add(cat_id)
        image = cv2.imread(str(run/row['detail_image']))
        cv2.imwrite(str(DIRECTORY/f'{cat_id}.png'), image[100:525, 150:660])
        manifest.append({'cat_id': cat_id, 'source': row['detail_image'], 'index': gold['index']})
    safe_write_json(DIRECTORY/'manifest.json', {'source_run': run.name, 'templates': manifest})
    print(f'{len(manifest)} portrait references')


if __name__ == '__main__':
    build()

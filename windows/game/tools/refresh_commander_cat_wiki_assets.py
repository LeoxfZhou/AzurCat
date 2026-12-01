#!/usr/bin/env python3
"""Stage and validate Wiki facts and images before a recoverable publication."""

from __future__ import annotations

import csv
import argparse
import hashlib
import json
import pathlib
import shutil
import sys
import tempfile
import time
import datetime
import cv2
import numpy as np
from commander_cat_wiki_catalog import supplement, csv_bytes, validate
from local_transaction import commit, recover
import urllib.parse
import urllib.request
from urllib.error import HTTPError, URLError


ROOT = pathlib.Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "azur_lane" / "commander_cats"
ASSETS = ROOT / "data" / "azur_lane" / "assets" / "commander_cats"
STAGING = ROOT / "cache" / "commander_cats.pending"
PENDING_MANIFEST = ROOT / "cache" / "commander_cat_image_sources.csv.pending"
PREVIEW = ROOT / "cache" / "commander_cat_wiki_refresh_preview.json"
API = "https://wiki.biligame.com/blhx/api.php"
PAGE = "指挥喵"


def fetch(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "AzurLaneCommanderCatLocal/1.0"})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.read()
        except (HTTPError, URLError):
            if attempt == 3:
                raise
            time.sleep(2 ** attempt)
    raise RuntimeError("unreachable")


def api(params: dict[str, str]) -> dict:
    url = API + "?" + urllib.parse.urlencode(params)
    value=json.loads(fetch(url))
    if 'error' in value:raise RuntimeError('WIKI API: '+str(value['error']))
    return value


def write_json(path: pathlib.Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)


def existing_hashes() -> dict[str, str]:
    manifest = DATA / "commander_cat_image_sources.csv"
    if not manifest.exists():
        return {}
    with manifest.open(encoding="utf-8", newline="") as source:
        return {row["cat_id"]: row["sha256"] for row in csv.DictReader(source)}


def prepare() -> dict:
    if STAGING.exists():
        shutil.rmtree(STAGING)
    STAGING.mkdir(parents=True)
    parsed = api({"action": "parse", "page": PAGE, "prop": "images|wikitext", "format": "json"})
    cats,talents,routes,added,unsupported,sources=supplement(api,DATA,parsed['parse']['wikitext']['*'])
    validate(cats,talents,routes)
    for filename,rows in [('commander_cats.csv',cats),('commander_cat_talents.csv',talents),('commander_cat_fixed_routes.csv',routes)]:
        (STAGING/filename).write_bytes(csv_bytes(rows))
    write_json(STAGING/'wiki_sources.json',dict(fetched_at=datetime.datetime.now().isoformat(),
        page=parsed['parse'],species=sources))
    available = set(parsed["parse"]["images"])
    filenames = [f"{cat['name']}头像.png" for cat in cats]
    missing = [filename for filename in filenames if filename not in available]
    if missing:
        raise RuntimeError("WIKI page does not list avatars: " + ", ".join(missing))
    info = api({
        "action": "query",
        "titles": "|".join(f"File:{filename}" for filename in filenames),
        "prop": "imageinfo",
        "iiprop": "url|size|mime",
        "format": "json",
    })
    image_by_name = {
        page["title"].split(":", 1)[-1]: page["imageinfo"][0]
        for page in info["query"]["pages"].values()
        if "imageinfo" in page
    }
    rows: list[dict[str, str]] = []
    for cat in cats:
        filename = f"{cat['name']}头像.png"
        if filename not in image_by_name:
            raise RuntimeError(f"WIKI API did not return image info: {filename}")
        image = image_by_name[filename]
        content = fetch(image["url"])
        decoded=cv2.imdecode(np.frombuffer(content,dtype=np.uint8),cv2.IMREAD_UNCHANGED)
        if decoded is None or decoded.ndim!=3 or decoded.shape[2]!=4 or min(decoded.shape[:2])<64:
            raise ValueError(filename+'不是有效透明头像，禁止应用')
        digest = hashlib.sha256(content).hexdigest()
        target = STAGING / f"{cat['cat_id']}.png"
        with tempfile.NamedTemporaryFile(dir=STAGING, delete=False) as temporary:
            temporary.write(content)
            temporary_path = pathlib.Path(temporary.name)
        temporary_path.replace(target)
        rows.append({
            "cat_id": cat["cat_id"],
            "wiki_file_name": filename,
            "source_page": f"https://wiki.biligame.com/blhx/{urllib.parse.quote(PAGE)}",
            "image_url": image["url"],
            "sha256": digest,
        })

    # Recognition references are separate from the small GUI avatars.
    portraits={}
    for cat in cats:
        if cat['cat_id'] not in ('olaf','alexander'):continue
        filename=cat['name']+'立绘.png'
        response=api(dict(action='query',titles='File:'+filename,prop='imageinfo',iiprop='url',format='json'))
        info=next(iter(response['query']['pages'].values())).get('imageinfo')
        if not info:raise ValueError('缺少立绘：'+filename)
        content=fetch(info[0]['url'])
        decoded=cv2.imdecode(np.frombuffer(content,dtype=np.uint8),cv2.IMREAD_UNCHANGED)
        if decoded is None or decoded.ndim!=3 or decoded.shape[2]!=4:raise ValueError('立绘不是透明图片：'+filename)
        points=cv2.findNonZero(decoded[:,:,3])
        if points is None:raise ValueError('立绘为空：'+filename)
        x,y,w,h=cv2.boundingRect(points);crop=decoded[y:y+h,x:x+w]
        scale=min(510/w,425/h);crop=cv2.resize(crop,(round(w*scale),round(h*scale)))
        alpha=crop[:,:,3:4].astype(float)/255
        rgb=(crop[:,:,:3]*alpha+235*(1-alpha)).astype(np.uint8)
        target='portrait-'+cat['cat_id']+'.png';cv2.imwrite(str(STAGING/target),rgb)
        portraits[target]=dict(cat_id=cat['cat_id'],url=info[0]['url'],source_sha256=hashlib.sha256(content).hexdigest())

    with PENDING_MANIFEST.open("w", encoding="utf-8", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    previous = existing_hashes()
    names = {cat["cat_id"]: cat["name"] for cat in cats}
    changes = []
    for row in rows:
        old = previous.get(row["cat_id"])
        if old != row["sha256"]:
            changes.append({
                "cat_id": row["cat_id"],
                "name": names[row["cat_id"]],
                "status": "新增" if old is None else "头像已变化",
            })
    for cat_id in sorted(set(previous) - {row["cat_id"] for row in rows}):
        changes.append({"cat_id": cat_id, "name": cat_id, "status": "WIKI清单已移除"})
    result = {
        "ok": True,
        "downloaded": len(rows),
        "changed": changes,
        "unchanged": len(rows) - sum(1 for item in changes if item["status"] != "WIKI清单已移除"),
        "applied": False,
        "added_species": added,
        "portraits": portraits,
        "unsupported_species": unsupported,
        "fetched_at": datetime.datetime.now().isoformat(),
        "staged_hashes": {p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in STAGING.iterdir() if p.is_file()},
        "base_hashes": {p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in DATA.glob('*.csv')},
    }
    write_json(PREVIEW, result)
    return result


def require_idle():
    token=ROOT.parent/'automation/runtime/token.txt'
    if token.exists():
        try:
            request=urllib.request.Request('http://127.0.0.1:8765/api/status',headers={'X-Azur-Automation':token.read_text().strip()})
            with urllib.request.urlopen(request,timeout=5) as response:status=json.load(response)
        except URLError as exc:
            if getattr(exc.reason,'winerror',None)!=10061 and not isinstance(exc.reason,ConnectionRefusedError):
                raise RuntimeError('无法确认自动化是否空闲，请先关闭自动化服务再应用资料') from exc
        else:
            if status.get('job',{}).get('status')=='running':raise RuntimeError('自动化任务正在运行，请停止后再应用资料')


def apply() -> dict:
    result=json.loads(PREVIEW.read_text(encoding='utf-8'))
    if not result.get('ok') or result.get('applied') or not result.get('staged_hashes'):
        raise RuntimeError('没有待应用的完整预览，请重新检查更新')
    require_idle()
    if result.get('unsupported_species'):
        raise RuntimeError('发现尚未支持的猫种：'+'、'.join(result['unsupported_species'])+'；需要补齐规范资料后再应用')
    if not STAGING.exists() or len(list(STAGING.glob("*.png"))) != result['downloaded']+len(result.get('portraits',{})):
        raise RuntimeError("待应用头像数量与本次预览不符")
    with PENDING_MANIFEST.open(encoding="utf-8", newline="") as source:
        manifest=list(csv.DictReader(source))
        if len(manifest) != result['downloaded'] or len({r['cat_id'] for r in manifest})!=len(manifest):
            raise RuntimeError("待应用图片清单不完整")
    for filename,digest in result['base_hashes'].items():
        if hashlib.sha256((DATA/filename).read_bytes()).hexdigest()!=digest:raise ValueError('本地资料已变化，请重新预览')
    changes={}
    for filename,digest in result['staged_hashes'].items():
        if pathlib.Path(filename).name!=filename:raise ValueError('暂存文件路径异常')
        content=(STAGING/filename).read_bytes()
        if hashlib.sha256(content).hexdigest()!=digest:raise ValueError('暂存资料发生变化：'+filename)
        if filename in result.get('portraits',{}):
            changes[ROOT.parent/'automation/resource/portraits'/ (result['portraits'][filename]['cat_id']+'.png')]=content
        else:changes[(ASSETS if filename.endswith('.png') else DATA)/filename]=content
    changes[DATA/'wiki_portrait_sources.json']=json.dumps(result.get('portraits',{}),ensure_ascii=False,indent=2).encode('utf-8')
    for row in manifest:
        if result['staged_hashes'].get(row['cat_id']+'.png')!=row['sha256']:raise ValueError('头像清单校验失败')
    staged=[]
    for filename in ('commander_cats.csv','commander_cat_talents.csv','commander_cat_fixed_routes.csv'):
        with (STAGING/filename).open(encoding='utf-8',newline='') as f:staged.append(list(csv.DictReader(f)))
    validate(*staged)
    if {r['cat_id'] for r in manifest}!={r['cat_id'] for r in staged[0]}:raise ValueError('猫种和头像清单不一致')
    changes[DATA/'commander_cat_image_sources.csv']=PENDING_MANIFEST.read_bytes()
    result['backup']=commit(ROOT/'cache/wiki-transactions',changes)
    result["applied"] = True
    write_json(PREVIEW, result)
    return result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--prepare", action="store_true", help="下载到暂存区并生成差异预览")
    parser.add_argument("--apply", action="store_true", help="原子应用最近一次完整预览")
    parser.add_argument('--result',type=pathlib.Path,help='本次调用的独立结果文件')
    args = parser.parse_args()
    if args.prepare == args.apply:
        parser.error("必须且只能指定 --prepare 或 --apply")
    try:
        recover(ROOT/'cache/wiki-transactions')
        result = prepare() if args.prepare else apply()
    except Exception as error:
        if args.prepare:
            if STAGING.exists():
                shutil.rmtree(STAGING)
            PENDING_MANIFEST.unlink(missing_ok=True)
        result = {"ok": False, "error": str(error), "applied": False}
        write_json(PREVIEW, result)
        if args.result:write_json(args.result,result)
        print(json.dumps(result, ensure_ascii=False))
        sys.exit(1)
    if args.result:write_json(args.result,result)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()

"""Authenticated Web sync for the local inventory and verified observations."""

from __future__ import annotations

import csv
import json
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from functools import cached_property
from threading import Lock
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import uuid4

from . import graduation_state, storage

API = '/api/sync/azurlane/cats'
DEFAULTS = dict(server_url='https://xyhleo.me', token='',
                auto_sync_after_scan=False, auto_sync_after_train=False)
TOKEN = re.compile(r'azur_pat_[0-9a-f]{48}')
RUN_TIME = re.compile(r'(?:tasks-)?(\d{8}-\d{6})(?:-(\d{6}))?')
ERRORS = {
    (401, 'UNAUTHORIZED'): '令牌无效或已撤销',
    (403, 'FORBIDDEN_SCOPE'): '令牌缺少指挥猫同步权限',
    (400, 'VALIDATION_FAILED'): 'Web 端拒绝了同步数据，请检查本地记录',
    (422, 'VALIDATION_FAILED'): 'Web 端无法处理同步数据，请检查观测时间和记录',
    (409, 'SYNC_DROP_GUARD'): 'Web 防误删保护已拦截此次同步',
    (409, 'REQUEST_ID_CONFLICT'): '请求编号冲突，请重新发起同步',
    (429, 'RATE_LIMITED'): '请求过于频繁，请稍后重试',
}
LOG = logging.getLogger(__name__)
KEEP_GUARD = object()


def read_json(path, default):
    return json.loads(path.read_text(encoding='utf-8')) if path.exists() else default


def local_time(value):
    """Normalize ISO dates or a local scan/task identifier to a zoned timestamp."""
    if not isinstance(value, str):
        return None
    try:
        run = RUN_TIME.fullmatch(value)
        if run:
            value = datetime.strptime(run[1], '%Y%m%d-%H%M%S')
            if run[2]:
                value = value.replace(microsecond=int(run[2]))
        else:
            if not re.match(r'^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}', value):
                return None
            value = datetime.fromisoformat(value)
        return (value if value.tzinfo else value.astimezone()).isoformat()
    except (ValueError, OverflowError, OSError):
        return None


def inventory_records(path):
    with path.open(encoding='utf-8-sig', newline='') as stream:
        return [
            dict(instanceId=row['instance_id'], catId=row['cat_id'], nickname=row['nickname'],
                 talentIds=[part.strip() for part in row['initial_talent_ids'].split('+') if part.strip()])
            for row in csv.DictReader(stream)
        ]


def evidence_key(evidence):
    images = evidence.get('images')
    if isinstance(images, dict) and images:
        return tuple(sorted(images.items()))
    return None


class ObservationTimes:
    def __init__(self, runs):
        self.runs = runs

    @cached_property
    def scans(self):
        matches = {}
        for path in sorted(self.runs.glob('*/scan.json'), reverse=True):
            observed = local_time(path.parent.name)
            if not observed:
                continue
            try:
                stage = read_json(path, {})
            except (OSError, ValueError):
                continue
            for row in stage.get('cats', []):
                evidence = row.get('current_evidence', {})
                key = evidence_key(evidence)
                if not row.get('instance_id') or not evidence.get('verified') or not key:
                    continue
                captures = [local_time(name.split('/')[1]) for name, _ in key
                            if name.startswith('task-updates/')]
                matches.setdefault((row['instance_id'], key), max(filter(None, captures), default=observed))
        return matches

    def for_record(self, instance, record):
        for field in ('observedAt', 'observed_at', 'task_id', 'scan_id', 'run_id'):
            if stamp := local_time(record.get(field)):
                return stamp
        evidence = record.get('evidence')
        if isinstance(evidence, str):
            return local_time(evidence.split('/')[0])
        if isinstance(evidence, dict) and (key := evidence_key(evidence)):
            return self.scans.get((instance, key))
        return None


def cultivation_records(values, inventory, runs):
    times = ObservationTimes(runs)
    result = []
    for cat in inventory:
        instance = cat['instanceId']
        record = values.get(instance, {})
        fact = record.get('fact', {})
        if (fact.get('cat_id') != cat['catId'] or
                sorted(fact.get('initial') or []) != sorted(cat['talentIds'])):
            continue
        observed = times.for_record(instance, record)
        if not observed:
            continue
        current = record.get('current')
        target = record.get('target')
        completed = record.get('completed_target')
        if completed is None:
            completed = []
        if not all(isinstance(items, list) and all(isinstance(item, str) for item in items)
                   for items in (current, target, completed)):
            continue
        result.append(dict(instanceId=instance, sourceInstanceId=instance,
                           fact=dict(cat_id=cat['catId'], initial=list(fact['initial'])),
                           current=current, target=target, completed_target=completed, observedAt=observed))
    return result


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class SyncError(Exception):
    def __init__(self, message, guard=None):
        super().__init__(message)
        self.guard = guard


def server_url(value):
    try:
        url = value.strip().rstrip('/')
        parts = urlsplit(url)
        if (parts.scheme != 'https' or not parts.hostname or parts.username is not None
                or parts.password is not None or parts.path or parts.query or parts.fragment
                or re.search(r'[\s\\?#]', url) or parts.port == 0):
            raise ValueError()
        return url
    except (AttributeError, ValueError):
        raise ValueError('服务器地址须为 HTTPS 站点地址，例如 https://xyhleo.me') from None


def request(config, payload=None):
    if not config['token']:
        raise SyncError('请先保存 Web 同步令牌')
    headers = {'Authorization': 'Bearer ' + config['token'], 'Accept': 'application/json'}
    path = API + '/status'
    data = None
    if payload is not None:
        path = API
        headers.update({'Content-Type': 'application/json; charset=utf-8', 'X-Request-ID': str(uuid4())})
        data = json.dumps(payload, ensure_ascii=False).encode('utf-8')
    req = Request(server_url(config['server_url']) + path, data=data, headers=headers)
    opener = build_opener(NoRedirect())
    for attempt in range(2):
        try:
            with opener.open(req, timeout=8) as response:
                result = json.load(response)
            if not isinstance(result, dict) or result.get('ok') is not True:
                raise SyncError('Web 端返回了无效的同步响应')
            return result
        except HTTPError as exc:
            with exc:
                try:
                    body = json.load(exc)
                except (ValueError, OSError):
                    body = {}
            body = body if isinstance(body, dict) else {}
            error = body.get('error')
            code = body.get('code') or (error.get('code') if isinstance(error, dict) else error)
            code = code if isinstance(code, str) else ''
            guard = body.get('guard') or (error.get('guard') if isinstance(error, dict) else None)
            counts = ('previousCount', 'incomingCount', 'droppedCount')
            safe_guard = None
            if ((exc.code, code) == (409, 'SYNC_DROP_GUARD') and isinstance(guard, dict)
                    and all(type(guard.get(key)) is int and guard[key] >= 0 for key in counts)):
                safe_guard = {key: guard[key] for key in counts}
            raise SyncError(ERRORS.get((exc.code, code), f'Web 请求失败（HTTP {exc.code}）'), safe_guard) from None
        except (URLError, TimeoutError, OSError) as exc:
            timed_out = isinstance(getattr(exc, 'reason', exc), TimeoutError)
            if attempt == 0 and timed_out:
                continue
            raise SyncError('Web 连接超时' if timed_out else '无法连接 Web 服务器') from None
        except ValueError:
            raise SyncError('Web 端返回了无效的同步响应') from None


class WebSync:
    def __init__(self, runtime=None, inventory=None, runs=None):
        self.runtime = runtime if runtime is not None else storage.RUNTIME
        self.config_path = self.runtime / 'web_sync.json'
        self.status_path = self.runtime / 'web_sync_status.json'
        self.inventory = inventory
        self.runs = runs if runs is not None else storage.RUNS
        self.lock = Lock()
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix='web-sync')
        self.generation = 0
        self.pending = None
        self.connection = None
        self.activity = {}
        self.results = {}

    def config(self):
        return {**DEFAULTS, **read_json(self.config_path, {})}

    def snapshot(self):
        with self.lock:
            config = self.config()
            status = read_json(self.status_path, None)
            if status and status.get('state') == 'blocked' and not self.pending:
                status = {**status, 'message': 'Web 防误删保护已拦截。请重新发起同步以确认。'}
            return {
                **{key: config[key] for key in DEFAULTS if key != 'token'},
                'token_mask': config['token'][:13] + '••••' if config['token'] else '',
                'status': status, 'connection': self.connection,
                'guard': self.pending[1] if self.pending else None,
                'activity': [dict(item) for item in self.activity.values()],
                'results': dict(self.results),
            }

    def save(self, payload):
        with self.lock:
            old = self.config()
            url = server_url(payload.get('server_url', old['server_url']))
            token = payload.get('token', '')
            if not isinstance(token, str) or (token and not TOKEN.fullmatch(token)):
                raise ValueError('令牌须为 azur_pat_ 后接 48 位小写十六进制字符')
            if url != old['server_url'] and not token and old['token']:
                raise ValueError('更换服务器地址时请重新输入该站点的令牌')
            config = dict(server_url=url, token=token or old['token'])
            for key in ('auto_sync_after_scan', 'auto_sync_after_train'):
                value = payload.get(key, old[key])
                if type(value) is not bool:
                    raise ValueError('自动同步开关须为布尔值')
                config[key] = value
            storage.safe_write_json(self.config_path, config)
            if url != old['server_url'] or config['token'] != old['token']:
                self.generation += 1
                self.pending = self.connection = None
                self.results.clear()
                self.activity.clear()
                try:
                    self.status_path.unlink(missing_ok=True)
                except OSError:
                    LOG.warning('Web 同步：无法清除旧状态')
        return self.snapshot()

    def payload(self, mode, scan_id=None, observations=None):
        inventory = inventory_records(self.inventory if self.inventory is not None else storage.INVENTORY)
        if not scan_id:
            pointer = self.runtime / 'current_run.txt'
            if pointer.exists():
                candidate = pointer.read_text(encoding='ascii').strip()
                if RUN_TIME.fullmatch(candidate):
                    stage = read_json(self.runs / candidate / 'scan.json', {})
                    if stage.get('applied'):
                        scan_id = candidate
        values = graduation_state.read() if observations is None else observations
        records = cultivation_records(values, inventory, self.runs)
        result = dict(schemaVersion=1, source='windows-azurcat', mode=mode, force=False)
        if scan_id:
            result['scanId'] = scan_id
        if mode == 'full':
            result['inventory'] = inventory
        if records or mode == 'cultivation':
            result['cultivation'] = {'records': records}
        return result

    def _complete(self, generation, result, activity, pending=KEEP_GUARD):
        action, trigger = activity['action'], activity['trigger']
        result = {**result, 'action': action, 'trigger': trigger, 'time': datetime.now().astimezone().isoformat()}
        with self.lock:
            if generation != self.generation:
                return
            if action == 'status':
                self.connection = result
                return
            if pending is not KEEP_GUARD:
                self.pending = pending
            self.results[trigger] = result
            if result['state'] in ('blocked', 'error'):
                LOG.warning('Web 同步：%s', result['message'])
            try:
                storage.safe_write_json(self.status_path, result)
            except OSError:
                LOG.warning('Web 同步：无法保存状态')

    def _run(self, config, generation, activity, scan_id=None, observations=None, confirmation=None):
        action = activity['action']
        with self.lock:
            if generation != self.generation:
                return
            if activity['trigger'] == 'automatic':
                setting = 'auto_sync_after_scan' if action == 'full' else 'auto_sync_after_train'
                if not self.config()[setting]:
                    return
            activity['state'] = 'running'
            pending = self.pending
            if action == 'full' or (action == 'force' and pending and pending[1]['id'] == confirmation):
                self.pending = None
        try:
            if action == 'status':
                result = request(config)
                cloud = result.get('azurlane')
                count = cloud.get('catCount') if isinstance(cloud, dict) else None
                if type(count) is not int or count < 0:
                    raise SyncError('Web 端返回了无效的库存猫数')
                self._complete(generation, dict(state='success', message=f'连接成功，云端库存 {count} 只'), activity)
                return
            if action == 'force':
                if not pending or pending[1]['id'] != confirmation:
                    raise ValueError('这次强制同步确认已失效，请重新发起同步')
                original = pending[0]
                payload = self.payload(original['mode'], original.get('scanId'), observations=pending[2])
                if payload != original:
                    raise SyncError('本地数据已变化，请重新发起同步并确认最新数量')
                payload['force'] = True
            else:
                payload = self.payload(action, scan_id, observations)
            count = len(payload['inventory']) if payload['mode'] == 'full' else len(payload['cultivation']['records'])
            if payload['mode'] == 'cultivation' and not count:
                raise SyncError('没有与当前库存匹配的有效培养记录')
            try:
                request(config, payload)
            except SyncError as exc:
                if exc.guard and action == 'full':
                    guard = {**exc.guard, 'id': str(uuid4())}
                    self._complete(generation, dict(state='blocked', message=str(exc)), activity, (payload, guard, observations))
                    return
                raise
            label = '只指挥猫' if payload['mode'] == 'full' else '条培养记录'
            self._complete(generation, dict(state='success', message=f'同步成功，已上传 {count} {label}', count=count), activity)
        except SyncError as exc:
            self._complete(generation, dict(state='error', message=str(exc)), activity)
        except (ValueError, TypeError, KeyError, OSError):
            if action == 'force' and (not pending or pending[1]['id'] != confirmation):
                raise
            self._complete(generation, dict(state='error', message='无法读取本地同步数据'), activity)

    def submit(self, action, *, automatic=False, **kwargs):
        with self.lock:
            config = self.config()
            if automatic:
                setting = 'auto_sync_after_scan' if action == 'full' else 'auto_sync_after_train'
                if not config[setting]:
                    return
            generation = self.generation
            activity = dict(action=action, trigger='automatic' if automatic else 'manual', state='queued')
            ticket = str(uuid4())
            self.activity[ticket] = activity

            def work():
                try:
                    self._run(config, generation, activity, **kwargs)
                finally:
                    with self.lock:
                        self.activity.pop(ticket, None)

            try:
                future = self.worker.submit(work)
            except RuntimeError:
                self.activity.pop(ticket, None)
                raise
        if not automatic:
            future.result()
            return self.snapshot()


service = WebSync()


def after_inventory(scan_id):
    try:
        service.submit('full', automatic=True, scan_id=scan_id)
    except Exception:
        LOG.warning('Web 同步：无法安排扫描后的同步')


def after_training(cat, target, current, complete, evidence, scan_id):
    try:
        observations = graduation_state.observe(cat, target, current, complete, evidence, return_record=True)
        service.submit('cultivation', automatic=True, scan_id=scan_id, observations={cat['id']: observations})
    except Exception:
        LOG.warning('Web 同步：无法记录或安排培养后的同步')

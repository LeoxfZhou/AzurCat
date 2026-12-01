import json
import re
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from automation import graduation_state, server, storage, web_sync


TOKEN = 'azur_pat_' + '1234' + 'a' * 44
ROW = dict(instance_id='CAT0036', cat_id='bonny', nickname='小猫',
           initial_talent_ids=' fixed_battle_flag + + engine_vanguard_1 ')
FACT = dict(cat_id='bonny', initial=['engine_vanguard_1', 'fixed_battle_flag'])


class WebSyncTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.inventory = self.root / 'inventory.csv'
        self.runs = self.root / 'runs'
        self.sync = web_sync.WebSync(self.root, self.inventory, self.runs)
        for obj, name, value in [(storage, 'INVENTORY', self.inventory),
                                 (graduation_state, 'PATH', self.root / 'graduation.json'),
                                 (web_sync, 'service', self.sync)]:
            patcher = patch.object(obj, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(self.sync.worker.shutdown)
        storage.save_inventory([ROW])
        self.requests = []
        self.guard = False
        self.fail = False
        self.entered = threading.Event()
        self.release = threading.Event()
        self.release.set()
        owner = self

        class MockWeb(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def respond(self, status, result):
                data = json.dumps(result).encode()
                self.send_response(status)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                owner.requests.append((self.path, dict(self.headers), None))
                self.respond(200, {'ok': True, 'azurlane': {'catCount': 6}, 'token': {'value': TOKEN}})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                owner.requests.append((self.path, dict(self.headers), body))
                owner.entered.set()
                owner.release.wait(5)
                if owner.fail:
                    self.respond(503, {'error': TOKEN})
                elif owner.guard and not body['force']:
                    self.respond(409, {'code': 'SYNC_DROP_GUARD', 'guard': {
                        'previousCount': 6, 'incomingCount': 1, 'droppedCount': 5, 'dropRatio': 5/6}})
                else:
                    self.respond(200, {'ok': True})

        self.mock = self.start_server(MockWeb)
        # Exercise urllib's actual HTTP stack against a loopback mock without
        # bypassing production HTTPS URL validation or requiring certificates.
        patcher = patch.object(web_sync, 'Request', side_effect=lambda url, **kwargs:
                               Request(url.replace('https://xyhleo.me', self.mock, 1), **kwargs))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.release.set)

    def start_server(self, handler):
        httpd = ThreadingHTTPServer(('127.0.0.1', 0), handler)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        return f'http://127.0.0.1:{httpd.server_port}'

    def configure(self, **extra):
        return self.sync.save({'token': TOKEN, **extra})

    def wait_for_worker(self):
        self.sync.worker.submit(lambda: None).result(timeout=8)

    def test_inventory_csv(self):
        self.assertEqual(web_sync.inventory_records(self.inventory), [
            dict(instanceId='CAT0036', catId='bonny', nickname='小猫',
                 talentIds=['fixed_battle_flag', 'engine_vanguard_1'])])

    def test_cultivation_serialization_and_legacy_timestamps(self):
        image = {'page01.png': 'matching-hash'}
        record = dict(fact=FACT, current=['engine_vanguard_2'], target=['engine_vanguard_3'],
                      completed_target=None, evidence={'images': image})
        storage.safe_write_json(self.runs / '20261117-222745/scan.json', {'cats': [
            dict(instance_id='CAT0036', current_evidence={'images': image, 'verified': True})]})
        storage.safe_write_json(graduation_state.PATH, {'CAT0036': record})
        self.configure()
        status = self.sync.submit('full')['status']
        self.assertEqual(status['count'], 1)
        path, headers, body = self.requests[0]
        self.assertEqual(path, web_sync.API)
        self.assertEqual(headers['Authorization'], 'Bearer ' + TOKEN)
        self.assertEqual(headers['Content-Type'], 'application/json; charset=utf-8')
        self.assertEqual(body['mode'], 'full')
        self.assertEqual(body['schemaVersion'], 1)
        self.assertEqual(body['source'], 'windows-azurcat')
        self.assertFalse(body['force'])
        sent = body['cultivation']['records'][0]
        self.assertEqual(sent['completed_target'], [])
        self.assertNotIn('evidence', sent)
        self.assertEqual(sent['instanceId'], sent['sourceInstanceId'])
        self.assertRegex(sent['observedAt'], r'^2026-11-17T22:27:45[+-]\d\d:\d\d$')
        for evidence, expected in [('tasks-20261201-211500-123456/screenshot.png', '2026-12-01T21:15:00'),
                                   ('unknown/screenshot.png', None)]:
            record['evidence'] = evidence
            records = web_sync.cultivation_records({'CAT0036': record}, body['inventory'], self.runs)
            if expected:
                self.assertTrue(records[0]['observedAt'].startswith(expected))
            else:
                self.assertEqual(records, [])
        record['observedAt'] = '2026-12-01T21:15:00+08:00'
        self.assertEqual(web_sync.cultivation_records({'CAT0036': record}, body['inventory'], self.runs)
                         [0]['observedAt'], record['observedAt'])

    def test_local_routes_and_token_mask(self):
        local = self.start_server(server.handler_type(SimpleNamespace(token='local-key')))
        def call(path='', data=None, authorized=True):
            req = Request(local + '/api/web-sync' + path,
                          None if data is None else json.dumps(data).encode(),
                          {'X-Azur-Automation': 'local-key'} if authorized else {})
            with urlopen(req, timeout=5) as response:
                return json.load(response)
        with self.assertRaises(HTTPError) as rejected:
            call('/settings', {'token': TOKEN}, authorized=False)
        self.assertEqual(rejected.exception.code, 403)
        initial = call()
        self.assertEqual(initial['server_url'], 'https://xyhleo.me')
        self.assertFalse(initial['auto_sync_after_scan'])
        self.assertFalse(initial['auto_sync_after_train'])
        self.assertEqual(call('/settings', {'token': TOKEN})['token_mask'], 'azur_pat_1234••••')
        self.assertEqual(call('/settings', {'token': ''})['token_mask'], 'azur_pat_1234••••')
        state = call('/test', {})
        self.assertIn('连接成功，云端库存 6 只', state['connection']['message'])
        self.assertNotIn(TOKEN, json.dumps(state))
        self.assertEqual(self.requests[0][0], web_sync.API + '/status')
        self.assertEqual(self.requests[0][1]['Authorization'], 'Bearer ' + TOKEN)

    def test_guard_requires_confirmation_and_new_request_id(self):
        self.configure(auto_sync_after_scan=True)
        self.guard = True
        web_sync.after_inventory('20261117-222745')
        self.wait_for_worker()
        self.assertEqual(len(self.requests), 1)
        self.assertFalse(self.requests[0][2]['force'])
        self.assertEqual(self.requests[0][2]['scanId'], '20261117-222745')
        state = self.sync.snapshot()
        self.assertEqual(state['status']['state'], 'blocked')
        self.assertEqual(state['guard']['droppedCount'], 5)
        with self.assertRaisesRegex(ValueError, '已失效'):
            self.sync.submit('force', confirmation='wrong')
        self.assertEqual(len(self.requests), 1)
        state = self.sync.submit('force', confirmation=state['guard']['id'])
        self.assertEqual(state['status']['state'], 'success')
        self.assertIsNone(state['guard'])
        self.assertTrue(self.requests[1][2]['force'])
        ids = [headers['X-Request-Id'] for _, headers, _ in self.requests]
        for value in ids:
            self.assertRegex(value, r'^[\da-f]{8}-[\da-f]{4}-4[\da-f]{3}-[89ab][\da-f]{3}-[\da-f]{12}$')
        self.assertNotEqual(*ids)

    def test_changed_inventory_rejects_old_confirmation(self):
        self.configure()
        self.guard = True
        confirmation = self.sync.submit('full')['guard']['id']
        storage.save_inventory([dict(ROW, nickname='新昵称')])
        result = self.sync.submit('force', confirmation=confirmation)
        self.assertIn('本地数据已变化', result['status']['message'])
        self.assertEqual(len(self.requests), 1)

    def test_scan_network_failure_does_not_block_inventory_save(self):
        self.configure(auto_sync_after_scan=True)
        self.release.clear()
        self.fail = True
        saved = threading.Event()
        def apply_scan():
            storage.save_inventory([dict(ROW, nickname='正式库存')])
            web_sync.after_inventory('20261117-222745')
            saved.set()
        thread = threading.Thread(target=apply_scan, daemon=True)
        thread.start()
        try:
            self.assertTrue(self.entered.wait(3))
            self.assertTrue(saved.wait(1), 'inventory save waited for the network')
            self.assertEqual(web_sync.inventory_records(self.inventory)[0]['nickname'], '正式库存')
        finally:
            self.release.set()
            thread.join(5)
        self.wait_for_worker()
        state = self.sync.snapshot()
        self.assertEqual(state['status']['state'], 'error')
        self.assertNotIn(TOKEN, json.dumps(state))

    def test_automatic_training_switch_and_readback(self):
        self.configure()
        cat = dict(id='CAT0036', **FACT)
        web_sync.after_training(cat, ['engine_vanguard_3'], ['engine_vanguard_2'], False,
                                'tasks-20261201-211500-123456/current.png', '20261117-222745')
        self.wait_for_worker()
        self.assertEqual(self.requests, [])
        self.assertIn('observedAt', graduation_state.read()['CAT0036'])
        self.sync.save({'auto_sync_after_train': True})
        web_sync.after_training(cat, ['engine_vanguard_3'], ['engine_vanguard_3'], True,
                                'tasks-20261201-211500-123456/current.png', '20261117-222745')
        self.wait_for_worker()
        body = self.requests[0][2]
        self.assertEqual(body['mode'], 'cultivation')
        self.assertNotIn('inventory', body)
        self.assertEqual(body['cultivation']['records'][0]['completed_target'], ['engine_vanguard_3'])
        self.assertEqual(self.sync.snapshot()['status']['count'], 1)

    def test_background_cultivation_keeps_full_inventory_confirmation(self):
        self.configure(auto_sync_after_train=True)
        self.guard = True
        guard = self.sync.submit('full')['guard']
        self.guard = False
        web_sync.after_training(dict(id='CAT0036', **FACT), ['engine_vanguard_3'], ['engine_vanguard_2'], False,
                                'tasks-20261201-211500-123456/current.png', '20261117-222745')
        self.wait_for_worker()
        state = self.sync.snapshot()
        self.assertEqual(state['guard'], guard)
        self.assertEqual(state['results']['automatic']['action'], 'cultivation')
        self.assertEqual(state['results']['manual']['state'], 'blocked')
        # The dialog stays available, but the old decision must be revalidated.
        outcome = self.sync.submit('force', confirmation=guard['id'])
        self.assertIn('本地数据已变化', outcome['status']['message'])
        self.assertEqual(len(self.requests), 2)

    def test_automatic_running_and_manual_queued_are_visible(self):
        self.configure(auto_sync_after_scan=True)
        self.release.clear()
        web_sync.after_inventory('20261117-222745')
        self.assertTrue(self.entered.wait(3))
        result = {}
        thread = threading.Thread(target=lambda: result.update(self.sync.submit('status')), daemon=True)
        thread.start()
        try:
            for _ in range(50):
                activity = self.sync.snapshot()['activity']
                if len(activity) == 2:
                    break
                threading.Event().wait(.02)
            self.assertEqual(activity, [
                dict(action='full', trigger='automatic', state='running'),
                dict(action='status', trigger='manual', state='queued')])
        finally:
            self.release.set()
            thread.join(5)
        self.assertEqual(result['connection']['state'], 'success')
        self.assertEqual(self.sync.snapshot()['activity'], [])


if __name__ == '__main__':
    unittest.main()

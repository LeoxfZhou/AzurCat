"""Local automation API used by the existing cat webpage."""

from __future__ import annotations

import json
import copy
import secrets
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

from .device import Scanner
from .device_settings import connected_devices, save_serial, selected_serial
from .rename import Renamer, pilot_is_valid
from .verification import automatically_verified, audit_stage
from .recognition import Recognizer
from .recognition import ROOT, SPECIES, TALENTS, read_csv
from .storage import RUNS, RUNTIME, reviewed_inventory, safe_write_json, safe_write_text, save_inventory, validate_record
from .storage import inventory_backups, restore_inventory
from .nickname_rules import rules
from . import task_runtime, scan_training, web_sync

PORT = 8765


class AutomationServer(ThreadingHTTPServer):
    allow_reuse_address = False

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


class AutomationState:
    def prepare_scan(self,stage,origin):
        if any(not r.get('current_evidence',{}).get('verified') for r in stage['cats']):
            from .scan_recovery import recover
            def progress(message):
                with self.lock:self.job.update(kind='recheck',status='running',current=message,error=message)
            recover(stage,Recognizer(),self.rename_stop,progress)
        return scan_training.prepare(stage,origin)

    def __init__(self):
        RUNTIME.mkdir(parents=True, exist_ok=True)
        self.token = secrets.token_hex(24)
        self.lock = threading.RLock()
        self.worker = None
        self.rename_stop = threading.Event()
        self.stage = None
        self.job = {"kind": "idle", "status": "idle", "error": ""}
        pointer = RUNTIME / "current_run.txt"
        if pointer.exists():
            candidate = RUNS / pointer.read_text(encoding="ascii").strip() / "scan.json"
            if candidate.exists():
                self.stage = json.loads(candidate.read_text(encoding="utf-8"))

    def snapshot(self):
        with self.lock:
            run = self.stage.get("run_id") if self.stage else None
            journal_path = RUNS / run / "rename.json" if run else None
            journal = json.loads(journal_path.read_text(encoding="utf-8")) if journal_path and journal_path.exists() else None
            marker = RUNTIME / "pilot.json"
            pilot = json.loads(marker.read_text(encoding="utf-8")) if marker.exists() else {}
            can_apply = False
            if (self.stage and self.stage.get('status') == 'complete' and
                    not self.stage.get('applied') and self.stage.get('device_serial') == selected_serial() and
                    not (self.worker and self.worker.is_alive())):
                try:
                    reviewed_inventory(self.stage)
                    can_apply = True
                except (ValueError, KeyError):
                    pass
            return {"job": dict(self.job), "stage": self.stage, "rename": journal,
                    'tasks': task_runtime.snapshot(),
                    'nickname_rules': rules(),
                    'can_apply': can_apply,
                    "pilot_ready": bool(run and pilot_is_valid(pilot, selected_serial()))}

    def update_stage(self, stage):
        with self.lock:
            self.stage = stage
            if self.job.get('kind') == 'scan':
                self.job['done'] = len(stage['cats'])
                self.job['total'] = stage.get('expected_count') or '?'
            safe_write_text(RUNTIME / "current_run.txt", stage["run_id"])

    def start_scan(self, resume=False, origin=""):
        with self.lock:
            if self.worker and self.worker.is_alive():
                raise ValueError("已有任务正在运行")
            if resume and (not self.stage or self.stage.get("status") not in ("failed", "running")
                           or self.stage.get("device_serial") != selected_serial()):
                raise ValueError("没有可恢复的当前设备扫描记录")
            resume_stage = self.stage if resume else None
            self.job = {"kind": "scan", "status": "running", "error": ""}
            self.rename_stop.clear()

            def work():
                try:
                    result = Scanner(on_progress=self.update_stage,
                                     resume_stage=resume_stage,stop_event=self.rename_stop).run()
                    with self.lock:
                        if result['status'] == 'complete' and not result.get('release_blocked') and \
                                all(automatically_verified(row) for row in result['cats']):
                            if result['device_serial'] != selected_serial():
                                raise ValueError('模拟器端口变化，取消自动入库')
                            records = reviewed_inventory(result)
                            save_inventory(records)
                            result['applied'] = True
                            safe_write_json(RUNS / result['run_id'] / 'scan.json', result)
                            web_sync.after_inventory(result['run_id'])
                        self.job = {"kind": "scan", "status": result["status"],
                                    "error": result.get("error", "")}
                        if result.get('assistance'):
                            self.job['status'] = 'needs_assistance'
                            self.job['error'] = f"{len(result['assistance'])} 只猫仍有识别疑问，请查看协助说明"
                    if result.get('applied'):
                        with self.lock:
                            self.job={'kind':'scan','status':'running','error':'','current':'生成统一改名预览'}
                        plan=self.prepare_scan(result,origin)
                        with self.lock:
                            self.job={'kind':'scan','status':'complete' if plan['status']=='ready' else 'needs_assistance',
                                      'error':plan.get('error','')}
                except Exception as error:
                    with self.lock:
                        self.job = {"kind": "scan", "status": "failed", "error": str(error)}

            self.worker = threading.Thread(target=work, daemon=True)
            self.worker.start()

    def review(self, payload):
        with self.lock:
            if self.worker and self.worker.is_alive():
                raise ValueError("任务运行期间不可复核")
            stage = self.stage
            if not stage or stage.get("status") != "complete":
                raise ValueError("请先完成整仓扫描，再逐只复核")
            marker = RUNTIME / "pilot.json"
            if marker.exists() and json.loads(marker.read_text(encoding="utf-8")).get("run_id") == stage["run_id"]:
                raise ValueError("本次扫描已完成游戏试改名，修改复核结果前请重新扫描")
            journal_path = RUNS / stage["run_id"] / "rename.json"
            if journal_path.exists():
                journal = json.loads(journal_path.read_text(encoding="utf-8"))
                if any(entry.get("status") == "verified" for entry in journal.get("items", [])):
                    raise ValueError("本次扫描已有游戏更名成功，修改复核结果前请重新扫描")
            item = next((row for row in stage["cats"] if row["scan_key"] == payload.get("scan_key")), None)
            if item is None:
                raise ValueError("扫描编号不存在")
            cat_id = payload.get("cat_id", item["cat_id"]["value"]).strip()
            nickname = payload.get("nickname", item["nickname"]["value"]).strip()
            talents = payload.get("initial_talent_ids")
            if talents is None:
                talents = [entry["value"] for entry in item["initial_talents"]]
            if not isinstance(talents, list):
                raise ValueError("天赋字段应为 ID 列表")
            validate_record(cat_id, nickname, talents)
            if "recognized" not in item:
                item["recognized"] = {"cat_id": copy.deepcopy(item["cat_id"]),
                                      "nickname": copy.deepcopy(item["nickname"]),
                                      "initial_talents": copy.deepcopy(item["initial_talents"])}
            item["cat_id"] = {"value": cat_id, "confidence": 1.0, "source": "reviewed"}
            item["nickname"] = {"value": nickname, "confidence": 1.0, "source": "reviewed"}
            item["initial_talents"] = [{"value": value, "confidence": 1.0,
                                         "source": "reviewed"} for value in talents]
            item["approved"] = True
            stage["applied"] = False
            if marker.exists():
                marker.unlink()
            stage_path = RUNS / stage["run_id"] / "scan.json"
            safe_write_json(stage_path, stage)
            return item

    def recheck(self,origin=""):
        with self.lock:
            if self.worker and self.worker.is_alive():
                raise ValueError('已有任务正在运行')
            if not self.stage or self.stage.get('status') != 'complete':
                raise ValueError('请先完成扫描')
            if self.stage.get('sync_mode')=='quick':
                raise ValueError('快速同步不要求整仓毕业判定；需要改名时请勾选“完整扫描并改名”，其他任务可直接开始')
            if self.stage.get('device_serial')!=selected_serial():
                raise ValueError('设备已变化，请先切回扫描时的模拟器')
            original = copy.deepcopy(self.stage)
            self.rename_stop.clear()
            self.job = {'kind': 'recheck', 'status': 'running', 'error': ''}
            def work():
                try:
                    result = copy.deepcopy(original)
                    run_dir = RUNS / result['run_id']
                    if result.get('applied'):
                        if any(not r.get('current_evidence',{}).get('verified') for r in result['cats']):
                            from .scan_recovery import recover
                            recover(result,Recognizer(),self.rename_stop,
                                    lambda message:self.job.update(current=message,error=message))
                        if self.rename_stop.is_set():raise ValueError('用户已停止重新识别')
                        scan_training.prepare(result,origin)
                    else:
                        for row in result['cats']:row['approved'] = False
                        recognizer=Recognizer()
                        audit_stage(recognizer, result, run_dir)
                        scan_training.repair_evidence(result,recognizer,self.rename_stop)
                    with self.lock:
                        backup_path = run_dir / 'scan-before-v2.json'
                        if not backup_path.exists():
                            safe_write_json(backup_path, original)
                        safe_write_json(run_dir / 'scan.json', result)
                        self.stage = result
                        plan=result.get('rename_plan',{}) if result.get('applied') else {}
                        error=plan.get('error','') or result.get('release_blocked','')
                        self.job = {'kind': 'recheck', 'status': 'needs_assistance' if error or result.get('assistance') else 'complete',
                                    'error': error}
                except Exception as error:
                    with self.lock:
                        self.job = {'kind': 'recheck', 'status': 'failed', 'error': str(error)}
            self.worker = threading.Thread(target=work, daemon=True)
            self.worker.start()

    def apply(self,origin=""):
        with self.lock:
            if self.worker and self.worker.is_alive():
                raise ValueError("扫描尚在运行")
            if not self.stage:
                raise ValueError("没有扫描结果")
            if self.stage.get("applied"):
                raise ValueError("本次扫描已应用库存")
            if self.stage.get("device_serial") != selected_serial():
                raise ValueError("模拟器端口已变化，请在当前设备重新扫描")
            records = reviewed_inventory(self.stage)
            save_inventory(records)
            self.stage["applied"] = True
            safe_write_json(RUNS / self.stage["run_id"] / "scan.json", self.stage)
            web_sync.after_inventory(self.stage['run_id'])
            self.job={'kind':'scan','status':'running','current':'生成统一改名预览','error':''}
            def prepare():
                try:plan=self.prepare_scan(self.stage,origin)
                except Exception as error:plan={'status':'needs_assistance','error':str(error)}
                with self.lock:
                    self.job={'kind':'scan','status':'complete' if plan['status']=='ready' else 'needs_assistance','error':plan.get('error','')}
            self.worker=threading.Thread(target=prepare,daemon=True);self.worker.start()
            return {"count": len(records), "run_id": self.stage["run_id"]}

    def start_rename(self, payload):
        with self.lock:
            if self.worker and self.worker.is_alive():
                raise ValueError("已有任务正在运行")
            if not self.stage or not self.stage.get("applied"):
                raise ValueError("请先复核并应用本次扫描库存")
            if self.stage.get("device_serial") != selected_serial():
                raise ValueError("模拟器端口已变化，请在当前设备重新扫描")
            plans = payload.get("plans")
            mode = payload.get("mode")
            if not isinstance(plans, list) or not plans or mode not in ("pilot", "batch"):
                raise ValueError("改名计划无效")
            if mode == "pilot" and len(plans) != 1:
                raise ValueError("单只猫试改名只能包含一只")
            if len({plan.get("id") for plan in plans if isinstance(plan, dict)}) != len(plans):
                raise ValueError("改名计划包含重复实例")
            plans=scan_training.validate(self.stage,plans,mode)
            self.job = {"kind": "rename", "status": "running", "error": ""}
            self.rename_stop.clear()

            def progress(journal):
                with self.lock:
                    self.job = {"kind": "rename", "status": journal["status"],
                                'stop_requested': self.rename_stop.is_set(),
                                'current': journal['items'][-1] if journal['items'] else None,
                                "error": journal.get("error", ""),
                                "done": sum(item["status"] == "verified" for item in journal["items"]),
                                "total": len(plans)}

            def work():
                try:
                    Renamer(self.stage, plans, mode, progress, self.rename_stop).run()
                except Exception as error:
                    with self.lock:
                        self.job = {"kind": "rename", "status": "failed", "error": str(error)}

            self.worker = threading.Thread(target=work, daemon=True)
            self.worker.start()

    def stop_rename(self):
        with self.lock:
            if self.job.get('kind') != 'rename' or not self.worker or not self.worker.is_alive():
                raise ValueError('当前没有正在运行的改名任务')
            self.rename_stop.set()
            self.job['stop_requested'] = True
            return {'ok': True}

    def task_settings(self, payload):
        with self.lock:
            if self.worker and self.worker.is_alive(): raise ValueError('任务运行时不能修改设置')
            return task_runtime.store_configuration(payload)

    def start_tasks(self, origin, preview_id=None):
        with self.lock:
            if self.worker and self.worker.is_alive(): raise ValueError('已有任务正在运行')
            preview=task_runtime.confirmed_feed(preview_id) if preview_id else None
            runner=task_runtime.TaskRun(self,origin,preview)
            self.rename_stop.clear()
            self.job={'kind':'tasks','status':'running','error':''}
            self.worker=threading.Thread(target=runner.run,daemon=True)
            self.worker.start()

    def stop_all(self):
        with self.lock:
            self.rename_stop.set()
            self.job['stop_requested']=True
            return {'ok':True}

    def set_device(self, payload):
        with self.lock:
            if self.worker and self.worker.is_alive():
                raise ValueError("任务运行期间不可更换模拟器端口")
            return {"serial": save_serial(payload.get("serial", ""))}

    def restore_backup(self, payload):
        with self.lock:
            if self.worker and self.worker.is_alive():
                raise ValueError('任务运行期间不可恢复库存')
            # Invalidate game-sync state before restoration, including on a
            # process interruption between the metadata and inventory writes.
            if self.stage:
                self.stage['applied'] = False
                safe_write_json(RUNS / self.stage['run_id'] / 'scan.json', self.stage)
            count = restore_inventory(payload.get('name', ''))
            return {'count': count}


def handler_type(state: AutomationState):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def _cors(self):
            origin = self.headers.get("Origin", "")
            if origin.startswith("http://127.0.0.1:") or origin.startswith("http://localhost:"):
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Vary", "Origin")
                self.send_header("Access-Control-Allow-Headers", "X-Azur-Automation, Content-Type")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")

        def _respond(self, status, value, binary=False, mime="application/json; charset=utf-8"):
            body = value if binary else json.dumps(value, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self._cors()
            self.end_headers()
            self.wfile.write(body)

        def _authorized(self):
            return secrets.compare_digest(self.headers.get("X-Azur-Automation", ""), state.token)

        def do_OPTIONS(self):
            self.send_response(204)
            self._cors()
            self.end_headers()

        def do_GET(self):
            if not self._authorized():
                return self._respond(403, {"error": "invalid automation token"})
            path = urlparse(self.path).path
            if path == "/api/status":
                return self._respond(200, state.snapshot())
            if path == "/api/web-sync":
                try:
                    return self._respond(200, web_sync.service.snapshot())
                except (OSError, ValueError, TypeError):
                    return self._respond(500, {"error": "无法读取 Web 同步设置"})
            if path == '/api/inventory/backups':
                return self._respond(200, {'backups': inventory_backups()})
            if path == "/api/catalog":
                return self._respond(200, {"species": [{"id": row["cat_id"], "name": row["name"]}
                                                       for row in read_csv(SPECIES)],
                                           "talents": [{"id": row["talent_id"], "name": row["name"]}
                                                       for row in read_csv(TALENTS)]})
            if path == "/api/device":
                return self._respond(200, {"serial": selected_serial(),
                                           "connected": connected_devices()})
            if path.startswith("/api/image/"):
                relative = unquote(path[len("/api/image/"):])
                candidate = (RUNS / relative).resolve()
                if not candidate.is_relative_to(RUNS.resolve()) or not candidate.is_file():
                    return self._respond(404, {"error": "image not found"})
                return self._respond(200, candidate.read_bytes(), True, "image/png")
            return self._respond(404, {"error": "not found"})

        def do_POST(self):
            if not self._authorized():
                return self._respond(403, {"error": "invalid automation token"})
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length > 1_000_000:
                    raise ValueError("请求过大")
                payload = json.loads(self.rfile.read(length) or b"{}")
                path = urlparse(self.path).path
                if path.startswith('/api/web-sync/'):
                    if not isinstance(payload, dict):
                        raise ValueError('Web 同步设置格式无效')
                    action = path.rsplit('/', 1)[-1]
                    if action == 'settings':
                        value = web_sync.service.save(payload)
                    elif action == 'test':
                        value = web_sync.service.submit('status')
                    elif action == 'push':
                        value = web_sync.service.submit('full')
                    elif action == 'force':
                        value = web_sync.service.submit('force', confirmation=payload.get('confirmation'))
                    else:
                        return self._respond(404, {"error": "not found"})
                elif path == "/api/scan/start":
                    state.start_scan(origin=self.headers.get("Origin",""))
                    value = {"ok": True}
                elif path == '/api/tasks/settings':
                    value={'ok':True,'config':state.task_settings(payload)}
                elif path == '/api/tasks/start':
                    state.start_tasks(self.headers.get('Origin',''))
                    value={'ok':True}
                elif path == '/api/tasks/feed-confirm':
                    if not payload.get('preview_id'):raise ValueError('缺少陪玩预览编号')
                    state.start_tasks(self.headers.get('Origin',''),payload['preview_id'])
                    value={'ok':True}
                elif path == '/api/tasks/stop':
                    value=state.stop_all()
                elif path == "/api/scan/resume":
                    state.start_scan(resume=True,origin=self.headers.get("Origin",""))
                    value = {"ok": True}
                elif path == '/api/scan/recheck':
                    state.recheck(origin=self.headers.get('Origin',''))
                    value = {'ok': True}
                elif path == "/api/scan/review":
                    value = {"ok": True, "row": state.review(payload)}
                elif path == "/api/scan/apply":
                    value = {"ok": True, **state.apply(origin=self.headers.get("Origin",""))}
                elif path == "/api/rename/start":
                    state.start_rename(payload)
                    value = {"ok": True}
                elif path == '/api/rename/stop':
                    value = state.stop_rename()
                elif path == "/api/device":
                    value = {"ok": True, **state.set_device(payload)}
                elif path == '/api/inventory/restore':
                    value = {'ok': True, **state.restore_backup(payload)}
                else:
                    return self._respond(404, {"error": "not found"})
                return self._respond(200, value)
            except (ValueError, KeyError) as error:
                return self._respond(400, {"error": str(error)})
            except Exception as error:
                return self._respond(500, {"error": str(error)})

    return Handler


def make_server():
    state = AutomationState()
    server = AutomationServer(("127.0.0.1", PORT), handler_type(state))
    try:
        safe_write_text(RUNTIME / "token.txt", state.token)
    except Exception:
        server.server_close()
        raise
    return server


if __name__ == "__main__":
    make_server().serve_forever()

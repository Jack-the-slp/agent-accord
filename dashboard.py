"""Loopback-only HTTP dashboard for local Agent Accord runs."""

import argparse
import json
import os
import secrets
import socket
import subprocess
import sys
import time
import webbrowser
from datetime import datetime
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock, Thread
from urllib.parse import quote, unquote, urlsplit

from accord_journal import approval_path, read_events, record_approval, stop_path, timestamp
from accord_providers import MODEL_LIST_COMMANDS, list_models, provider_info, scan_providers, valid_model_id


ROOT = Path(__file__).resolve().parent
ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/board.css": ("board.css", "text/css; charset=utf-8"),
    "/board.js": ("board.js", "text/javascript; charset=utf-8"),
}


@lru_cache(maxsize=24)
def load_run(path, modified, length):
    events = list(read_events(path))
    if not events or events[0].get("kind") != "started":
        return None
    return events


def process_has_exited(pid, started_at):
    if type(pid) is not int or not 0 < pid <= 0x7FFF_FFFF:
        return False
    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        except OSError:
            pass
        return False

    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    filetime_pointer = ctypes.POINTER(wintypes.FILETIME)
    kernel.GetProcessTimes.argtypes = (wintypes.HANDLE,) + (filetime_pointer,) * 4
    handle = kernel.OpenProcess(0x00100000 | 0x1000, False, pid)  # SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ctypes.get_last_error() == 87  # ERROR_INVALID_PARAMETER: no such positive PID
    try:
        if kernel.WaitForSingleObject(handle, 0) == 0:
            return True
        times = [wintypes.FILETIME() for _ in range(4)]
        if not kernel.GetProcessTimes(handle, *(ctypes.byref(value) for value in times)):
            return False
        creation = (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
        created_at = creation / 10_000_000 - 11_644_473_600
        # Journal timestamps have one-second precision. Reject reused PIDs created in later seconds.
        return created_at >= datetime.fromisoformat(started_at).timestamp() + 1
    except (TypeError, ValueError, OSError, OverflowError):
        return False
    finally:
        kernel.CloseHandle(handle)


def read_run(path):
    stat = path.stat()
    events = load_run(path, stat.st_mtime_ns, stat.st_size)
    if not events:
        return None
    first, last = events[0], events[-1]
    exited = last["kind"] != "finished" and process_has_exited(first.get("pid"), first["at"])
    if exited:
        # A process may have appended its final event between the read and the liveness check.
        stat = path.stat()
        events = load_run(path, stat.st_mtime_ns, stat.st_size) or events
        last = events[-1]
    status = "running"
    if last["kind"] == "finished":
        status = last["status"]
    elif exited:
        status = "interrupted"
    elif first.get("supports_stop") and stop_path(path).is_file():
        status = "stopping"
    elif last["kind"] == "approval_required":
        if approval_path(path).is_file():
            status = "queued"
        elif last["expires_at"] <= time.time():
            status = "approval_expired"
        else:
            status = "awaiting_approval"
    return {
        "id": path.stem, "title": first["title"], "started_at": first["at"],
        "updated_at": last["at"], "status": status, "project": first.get("project"),
    }, events


def text_report(run, events):
    labels = {
        "running": "运行中", "agreed": "已达成共识", "awaiting_approval": "等待拍板", "queued": "已批准，等待执行",
        "no_agreement": "未达成共识", "approval_expired": "审批已超时", "execution_blocked": "执行受阻",
        "review_passed": "审查通过", "review_failed": "审查未通过", "interrupted": "已中断", "error": "运行出错",
        "stopping": "停止中", "stopped": "已停止",
    }
    first = events[0]
    finished = next((item for item in reversed(events) if item["kind"] == "finished"), {})
    approval = next((item for item in reversed(events) if item["kind"] == "approval_required"), {})
    approved = next((item for item in reversed(events) if item["kind"] == "approved"), {})
    agreement = finished.get("agreement") or approval
    executor = finished.get("executor") or approved.get("executor")
    lines = [run["title"], "Agent Accord · 协作记录",
             f'结果　{labels.get(run["status"], run["status"])}', f'开始时间　{run["started_at"]}',
             "参与者　" + "、".join(agent["name"] for agent in first["agents"]), "", "任务说明", first["task"]]
    if agreement:
        lines.extend(["", "共识方案", agreement["plan"], f'方案版本　{agreement["plan_id"]}'])
    if executor:
        lines.append(f"执行者　{executor}")
    if finished.get("error"):
        lines.extend(["", "运行结束原因", finished["error"]])
    lines.extend(["", "讨论、投票与交付记录"])
    reply_labels = {"discuss": ("讨论方案", "proposal"), "revise": ("候选方案", "plan"),
                    "agree": ("投票", "reason"), "execute": ("执行", "summary"), "review": ("审查", "findings")}
    tracks_votes = any(event["kind"] == "plan_round" for event in events)
    request = None
    fragments = []
    for event in events:
        if event["kind"] == "request":
            request = event
            fragments.clear()
            continue
        if event["kind"] == "delta":
            if request and event["agent"] == request["agent"] and event["phase"] == request["phase"]:
                fragments.append(event["text"])
            continue
        if event["kind"] == "agent_error":
            phase = reply_labels.get(event["phase"], ("处理",))[0]
            lines.extend(["", f'{phase}失败 · {event["agent"]} · {event["at"]}', event["error"]])
            if fragments:
                lines.extend(["已收到的部分输出", "".join(fragments)])
            request = None
            fragments.clear()
            continue
        if event["kind"] == "vote_recorded":
            result = "同意" if event["approve"] else "提出异议"
            lines.extend(["", f'第 {event["round"]} 轮投票 · {event["agent"]} · {event["at"]}',
                          f'方案版本　{event["plan_id"]}', result, event["reason"]])
            continue
        if event["kind"] != "reply" or event.get("phase") not in reply_labels:
            continue
        request = None
        fragments.clear()
        if tracks_votes and event["phase"] == "agree":
            continue
        phase, field = reply_labels[event["phase"]]
        reply = event["reply"]
        lines.extend(["", f'{phase} · {event["agent"]} · {event["at"]}'])
        outcomes = {"agree": ("approve", "提出异议", "同意"), "execute": ("completed", "受阻", "完成"),
                    "review": ("pass", "需要修正", "通过")}.get(event["phase"])
        if outcomes:
            decision = reply.get(outcomes[0])
            if type(decision) is bool:
                lines.append(outcomes[1 + decision])
        lines.extend(reply[key] for key in ("overview", field, "explanation")
                     if isinstance(reply.get(key), str) and reply[key].strip())
    if request and fragments:
        lines.extend(["", f'已收到的部分输出 · {request["agent"]} · {request["at"]}', "".join(fragments)])
    return "\n".join(lines) + "\n"


class BoardServer(ThreadingHTTPServer):
    allow_reuse_address = os.name != "nt"
    allow_reuse_port = False

    def server_bind(self):
        if os.name == "nt":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def __init__(self, port, folder):
        super().__init__(("127.0.0.1", port), BoardHandler)
        self.folder = folder
        self.token = secrets.token_urlsafe(24)
        self.origin = f"http://127.0.0.1:{self.server_port}"
        self.jobs = set()
        self.jobs_lock = Lock()

    def get_file(self, name):
        if not name or Path(name).name != name or "/" in name or "\\" in name:
            raise ValueError("无效的运行编号")
        path = self.folder / (name + ".jsonl")
        if path.is_symlink() or not path.is_file():
            raise FileNotFoundError
        return path

    def start_run(self, data):
        selected = data.get("providers")
        if (not isinstance(selected, list) or not all(isinstance(item, str) for item in selected)
                or len(set(selected)) != len(selected) or len(selected) < 2):
            raise ValueError("请选择至少两个不同的 Agent")
        choices = scan_providers()
        if any(item not in choices or not choices[item]["available"] for item in selected):
            raise ValueError("所选 Agent 缺少可调用入口，请刷新扫描")
        title, task, project = (data.get(key) for key in ("title", "task", "project"))
        if not all(isinstance(value, str) and value.strip() for value in (title, task, project)):
            raise ValueError("请填写任务名称、任务说明和项目文件夹")
        if len(title) > 120 or len(task) > 12000:
            raise ValueError("任务名称最多 120 字，任务说明最多 12000 字")
        project_input = project.strip()
        if project_input.startswith('"') and project_input.endswith('"'):
            project_input = project_input[1:-1]
        raw_project = Path(project_input).expanduser()
        if not raw_project.is_absolute() or not raw_project.is_dir():
            raise ValueError("项目文件夹必须是本机已存在的绝对路径")
        project = raw_project.resolve()
        workers = [choices[item] for item in selected]
        models = data.get("models", {})
        if not isinstance(models, dict) or any(
            key not in selected or not valid_model_id(value) for key, value in models.items()
        ):
            raise ValueError("请为已选 Agent 填写有效的模型 ID")
        if any(item.get("model_required") and item["id"] not in models for item in workers):
            raise ValueError("请填写豆包的模型 ID 或火山方舟 Endpoint ID")
        review_count = sum(item["review"] for item in workers)
        human = data.get("execute") is True
        if human and review_count < 2:
            raise ValueError("拍板执行需选至少两个可审查项目的 Agent")
        config = {"agents": {
            item["label"]: {"provider": item["id"], "can_execute": item["review"],
                            **({"model": models[item["id"]]} if item["id"] in models else {}),
                            **({"command": item["argv"]} if item["argv"] else {})}
            for item in workers
        }}
        run_id = "run-" + secrets.token_hex(8)
        brief = self.folder / (run_id + ".task.md")
        settings = self.folder / (run_id + ".local.json")
        journal_path = self.folder / (run_id + ".jsonl")
        with self.jobs_lock:
            if project in self.jobs:
                raise ValueError("此项目已有看板发起的协作正在运行")
            try:
                brief.write_text(task.strip(), encoding="utf-8")
                settings.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
                command = [sys.executable, "-B", str(ROOT / "accord.py"), "--config", str(settings),
                           "--task", str(brief), "--project", str(project), "--title", title.strip(),
                           "--report", str(self.folder / (run_id + ".report.json")),
                           "--journal", str(journal_path)]
                if human:
                    command.append("--await-approval")
                process = subprocess.Popen(command, stdin=subprocess.DEVNULL)
            except OSError:
                brief.unlink(missing_ok=True)
                settings.unlink(missing_ok=True)
                raise
            self.jobs.add(project)
        start = {"title": title.strip(), "task": task.strip(), "project": str(project),
                 "mode": "human" if human else "plan", "agents": [
            {"name": item["label"], "provider": item["id"], "review": item["review"],
             "model": models.get(item["id"])} for item in workers
        ]}
        Thread(target=self.finish_run, args=(process, project, brief, settings, journal_path, start),
               daemon=True).start()
        return run_id

    def finish_run(self, process, project, brief, settings, journal_path, start):
        try:
            process.wait()
            events = list(read_events(journal_path)) if journal_path.exists() else []
            if not events or events[-1]["kind"] != "finished":
                with journal_path.open("a+b") as stream:
                    stream.seek(0)
                    content = stream.read()
                    if not content.endswith(b"\n"):
                        stream.truncate(content.rfind(b"\n") + 1)
                    if not events:
                        start_event = {"kind": "started", "at": timestamp(), **start}
                        stream.write((json.dumps(start_event, ensure_ascii=False) + "\n").encode("utf-8"))
                    message = "协作进程已退出" if events else "协作进程未能启动"
                    end = {"kind": "finished", "at": timestamp(), "status": "interrupted" if events else "error",
                           "error": f"{message}（退出码 {process.returncode}）"}
                    stream.write((json.dumps(end, ensure_ascii=False) + "\n").encode("utf-8"))
        finally:
            with self.jobs_lock:
                self.jobs.discard(project)
            brief.unlink(missing_ok=True)
            settings.unlink(missing_ok=True)


class BoardHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def send_data(self, status, body, content_type, filename=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        if filename:
            self.send_header("Content-Disposition", "attachment; filename*=UTF-8''" + quote(filename, safe=""))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, data, status=200):
        self.send_data(status, json.dumps(data, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def local_host(self):
        if self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}":
            return True
        self.send_json({"error": "看板只接受本机请求"}, 403)
        return False

    def do_GET(self):
        if not self.local_host():
            return
        path = urlsplit(self.path).path
        if path in ASSETS:
            filename, mime = ASSETS[path]
            self.send_data(200, (ROOT / "board" / filename).read_bytes(), mime)
        elif path == "/favicon.ico":
            self.send_data(204, b"", "image/x-icon")
        elif path == "/api/runs":
            runs = []
            for candidate in self.server.folder.glob("*.jsonl"):
                if candidate.is_symlink() or not candidate.is_file():
                    continue
                try:
                    run = read_run(candidate)
                except (OSError, ValueError, KeyError, TypeError):
                    continue
                if run:
                    runs.append(run[0])
            runs.sort(key=lambda run: run["started_at"], reverse=True)
            self.send_json({"runs": runs, "token": self.server.token})
        elif path == "/api/providers":
            self.send_json({"providers": provider_info(), "project": str(Path.cwd())})
        elif path.startswith("/api/runs/"):
            member = path.removeprefix("/api/runs/")
            export = member.endswith("/report.txt")
            try:
                name = member.removesuffix("/report.txt") if export else member
                run = read_run(self.server.get_file(unquote(name)))
                if not run:
                    raise FileNotFoundError
            except (OSError, ValueError, KeyError, TypeError):
                self.send_json({"error": "找不到这条运行记录"}, 404)
            else:
                if export:
                    self.send_data(200, text_report(*run).encode("utf-8"), "text/plain; charset=utf-8",
                                   filename=run[0]["id"] + "-report.txt")
                else:
                    self.send_json({"run": run[0], "events": run[1]})
        else:
            self.send_json({"error": "找不到页面"}, 404)

    def do_POST(self):
        if not self.local_host():
            return
        if self.headers.get("Origin") != self.server.origin or not secrets.compare_digest(
            self.headers.get("X-Accord-Token", ""), self.server.token
        ):
            self.send_json({"error": "请从本机看板提交操作"}, 403)
            return
        path = urlsplit(self.path).path
        if path.startswith("/api/models/"):
            provider = path.removeprefix("/api/models/")
            if provider not in MODEL_LIST_COMMANDS:
                self.send_json({"error": "该 Agent 支持手填模型 ID。"}, 404)
            else:
                try:
                    models = list_models(provider)
                except ValueError as error:
                    self.send_json({"error": str(error)}, 503)
                else:
                    self.send_json({"models": models})
            return
        if path.startswith("/api/runs/") and path.endswith("/stop"):
            name = unquote(path.removeprefix("/api/runs/").removesuffix("/stop"))
            try:
                journal = self.server.get_file(name)
                run = read_run(journal)
                if not run:
                    raise FileNotFoundError
                summary, events = run
                if not events[0].get("supports_stop") or summary["status"] not in (
                    "running", "awaiting_approval", "queued", "stopping"
                ):
                    raise ValueError("该运行当前无法停止")
                try:
                    stop_path(journal).touch(exist_ok=False)
                except FileExistsError:
                    pass
            except FileNotFoundError:
                self.send_json({"error": "找不到这条运行记录"}, 404)
            except ValueError as error:
                self.send_json({"error": str(error)}, 409)
            except OSError:
                self.send_json({"error": "无法保存停止请求，请检查运行目录"}, 500)
            else:
                self.send_json({"ok": True}, 202)
            return
        if path == "/api/demo":
            run_id = "demo-" + secrets.token_hex(4)
            try:
                process = demo_run(self.server.folder, run_id)
            except OSError:
                self.send_json({"error": "离线演示启动失败，请检查运行目录"}, 500)
            else:
                Thread(target=process.wait, daemon=True).start()
                self.send_json({"id": run_id}, 202)
            return
        if path == "/api/runs":
            try:
                data = self.read_request(64 * 1024)
                run_id = self.server.start_run(data)
            except (ValueError, UnicodeError) as error:
                self.send_json({"error": str(error)}, 400)
            except OSError:
                self.send_json({"error": "无法启动本机运行，请检查目录和权限"}, 500)
            else:
                self.send_json({"id": run_id}, 202)
            return
        if not path.startswith("/api/runs/") or not path.endswith("/approve"):
            self.send_json({"error": "找不到操作"}, 404)
            return
        try:
            data = self.read_request(4096)
            if not all(isinstance(data.get(key), str) for key in ("plan_id", "executor")):
                raise ValueError("缺少方案版本或执行者")
            name = unquote(path.removeprefix("/api/runs/").removesuffix("/approve"))
            journal = self.server.get_file(name)
            run = read_run(journal)
            if run and run[0]["status"] == "interrupted":
                raise ValueError("协作进程已中断，请重新发起协作")
            record_approval(journal, data["plan_id"], data["executor"])
        except FileExistsError:
            self.send_json({"error": "这版方案已经有人批准执行"}, 409)
        except FileNotFoundError:
            self.send_json({"error": "找不到这条运行记录"}, 404)
        except (ValueError, KeyError, TypeError) as error:
            self.send_json({"error": str(error)}, 400)
        else:
            self.send_json({"ok": True}, 202)

    def read_request(self, limit):
        length = int(self.headers.get("Content-Length", "0"))
        if not 0 < length <= limit:
            raise ValueError("请求大小无效")
        data = json.loads(self.rfile.read(length))
        if not isinstance(data, dict):
            raise ValueError("请求格式无效")
        return data


def demo_run(folder, run_id=None):
    title = "演示 · 验收交付文件"
    run_id = run_id or "demo-" + secrets.token_hex(4)
    workspace = folder / (run_id + "-project")
    workspace.mkdir()
    config = json.loads((ROOT / "examples" / "demo.json").read_text(encoding="utf-8"))
    for spec in config["agents"].values():
        spec["argv"][:2] = [sys.executable, str(ROOT / "examples" / "demo_agent.py")]
    config["agents"]["reviewer"]["can_execute"] = False
    setup = workspace / "demo.local.json"
    setup.write_text(json.dumps(config), encoding="utf-8")
    return subprocess.Popen([
        sys.executable, "-B", str(ROOT / "accord.py"), "--config", str(setup),
        "--task", str(ROOT / "examples" / "task.md"), "--project", str(workspace),
        "--report", str(folder / (run_id + ".report.json")), "--journal", str(folder / (run_id + ".jsonl")),
        "--title", title, "--await-approval",
    ], stdin=subprocess.DEVNULL)


def main():
    parser = argparse.ArgumentParser(description="Read and approve Agent Accord runs in a local dashboard.")
    parser.add_argument("--runs", type=Path, default=Path(".accord"))
    parser.add_argument("--port", type=int, default=8765, help="Local port (0 chooses a free port; default 8765)")
    parser.add_argument("--demo", action="store_true", help="Start a local demonstration run for approval")
    parser.add_argument("--open", action="store_true", help="Open the running dashboard in your default browser")
    args = parser.parse_args()
    if not 0 <= args.port <= 65535:
        parser.error("--port must be between 0 and 65535")
    folder = args.runs.resolve()
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        parser.exit(1, f"无法创建运行记录目录：{error}\n")
    try:
        server = BoardServer(args.port, folder)
    except OSError as error:
        parser.exit(1, f"无法监听本机端口 {args.port}：{error}\n"
                       "可以运行 python dashboard.py --port 0，让系统分配空闲端口。\n")
    with server:
        demo = demo_run(folder) if args.demo else None
        print(f"Agent Accord dashboard: {server.origin}", flush=True)
        if args.open:
            try:
                opened = webbrowser.open(server.origin)
            except (webbrowser.Error, OSError):
                opened = False
            if not opened:
                print("请在浏览器打开上方地址。", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            if demo and demo.poll() is None:
                demo.terminate()
                demo.wait()


if __name__ == "__main__":
    main()

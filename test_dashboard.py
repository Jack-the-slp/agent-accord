import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from unittest.mock import patch

from accord import parse_opencode_reply
from accord_journal import Journal, approval_path
from accord_providers import PROVIDERS, codex_result, default_cli, list_models, read_live, run_cli
from dashboard import BoardServer, demo_run, main, read_run, text_report


class DashboardTests(unittest.TestCase):
    def test_startup_opens_assigned_port_and_reports_busy_port(self):
        with tempfile.TemporaryDirectory(prefix="accord-launch-") as temporary:
            args = ["dashboard.py", "--runs", temporary, "--port", "0", "--open"]
            with patch.object(sys, "argv", args), patch.object(BoardServer, "serve_forever"), \
                    patch("dashboard.webbrowser.open", return_value=True) as open_browser:
                main()
                address = open_browser.call_args.args[0]
                self.assertRegex(address, r"^http://127\.0\.0\.1:[1-9][0-9]+$")

            with BoardServer(0, Path(temporary)) as active:
                args = ["dashboard.py", "--runs", temporary, "--port", str(active.server_port)]
                with (
                    patch.object(sys, "argv", args),
                    patch.object(BoardServer, "serve_forever"),
                    patch("sys.stderr") as stderr,
                    self.assertRaises(SystemExit) as error,
                ):
                    main()
                self.assertEqual(error.exception.code, 1)
                self.assertIn("--port 0", stderr.write.call_args.args[0])

    def test_dead_process_is_interrupted_without_rewriting_history(self):
        with subprocess.Popen([sys.executable, "-B", "-c", "pass"], stdin=subprocess.DEVNULL) as child:
            child.wait(timeout=5)
        with tempfile.TemporaryDirectory(prefix="accord-interrupted-") as temporary:
            path = Path(temporary) / "run.jsonl"
            journal = Journal(path)
            journal.emit("started", pid=child.pid, title="Fixture", task="Test", agents=[])
            journal.emit("approval_required", plan_id="candidate", candidates=["builder"], expires_at=time.time() + 30)
            journal.close()
            original = path.read_bytes()
            run, events = read_run(path)
            self.assertEqual(run["status"], "interrupted")
            self.assertEqual(events[-1]["kind"], "approval_required")
            self.assertEqual(path.read_bytes(), original)
            with BoardServer(0, Path(temporary)) as server:
                worker = Thread(target=server.serve_forever, daemon=True)
                worker.start()
                try:
                    approval = Request(server.origin + "/api/runs/run/approve",
                                       data=b'{"plan_id":"candidate","executor":"builder"}',
                                       headers={"Origin": server.origin, "X-Accord-Token": server.token})
                    with self.assertRaises(HTTPError) as rejected:
                        urlopen(approval, timeout=5)
                    with rejected.exception as response:
                        self.assertEqual(response.code, 400)
                        self.assertIn("已中断", json.load(response)["error"])
                    self.assertFalse(approval_path(path).exists())
                finally:
                    server.shutdown()
                    worker.join(timeout=5)

            path = Path(temporary) / "live.jsonl"
            journal = Journal(path)
            journal.emit("started", pid=os.getpid(), title="Live", task="Test", agents=[])
            journal.close()
            self.assertEqual(read_run(path)[0]["status"], "running")

    def test_scan_finds_cli_added_to_windows_path_after_start(self):
        registered = r"C:\Qoder\bin"
        executable = registered + r"\qoderclicn.exe"
        with (
            patch("accord_providers.registered_windows_path", return_value=registered),
            patch("accord_providers.shutil.which", side_effect=[None, None, executable]) as which,
        ):
            self.assertEqual(default_cli("qoder-cn", "qoderclicn", []), [executable])
            which.assert_called_with("qoderclicn.exe", path=registered)

    def test_model_catalog_only_returns_valid_model_ids(self):
        examples = (
            ("opencode", "models", "Models\nprovider/first\nprovider/first\nnot a/model\nprovider/second",
             ["provider/first", "provider/second"]),
            ("workbuddy", "--help", "  --model <model>  Currently supported: (auto, acme-1, not valid)\n  --other flag",
             ["auto", "acme-1"]),
        )
        for provider, command, output, expected in examples:
            scan = {provider: {"argv": ["cli"]}}
            completed = subprocess.CompletedProcess([], 0, output, "")
            with (
                self.subTest(provider=provider),
                patch("accord_providers.scan_providers", return_value=scan),
                patch("accord_providers.subprocess.run", return_value=completed) as run,
            ):
                self.assertEqual(list_models(provider), expected)
                self.assertEqual(run.call_args.args[0], ["cli", command])

    def test_approval_received_before_deadline_survives_final_poll(self):
        with tempfile.TemporaryDirectory(prefix="accord-test-") as temporary:
            for approved_at, expected in ((100.9, "builder"), (101.1, None)):
                with self.subTest(approved_at=approved_at):
                    path = Path(temporary) / f"approval-{approved_at}.jsonl"
                    journal = Journal(path)
                    decision = {"plan_id": "candidate", "executor": "builder", "approved_at": approved_at}
                    with patch("accord_journal.time.time", return_value=100), \
                            patch("accord_journal.time.monotonic", side_effect=[0, 0.9, 1.1]), \
                            patch("accord_journal.time.sleep",
                                  side_effect=lambda _: approval_path(path).write_text(json.dumps(decision))):
                        try:
                            self.assertEqual(journal.wait_for_executor({"plan_id": "candidate"}, ["builder"], 1), expected)
                        finally:
                            journal.close()

    def test_human_approval_runs_exact_executor_and_independent_review(self):
        with tempfile.TemporaryDirectory(prefix="accord-test-") as temporary:
            folder = Path(temporary).resolve()
            with BoardServer(0, folder) as server:
                worker = Thread(target=server.serve_forever, daemon=True)
                worker.start()
                process = demo_run(folder)
                try:
                    self.assert_workflow(server.origin, folder, process)
                finally:
                    if process.poll() is None:
                        process.terminate()
                        process.wait(timeout=5)
                    server.shutdown()
                    worker.join(timeout=5)

    def test_stop_from_dashboard_prevents_approval_and_execution(self):
        with tempfile.TemporaryDirectory(prefix="accord-stop-") as temporary:
            folder = Path(temporary).resolve()
            with BoardServer(0, folder) as server:
                worker = Thread(target=server.serve_forever, daemon=True)
                worker.start()
                process = demo_run(folder)
                try:
                    deadline = time.monotonic() + 10
                    while time.monotonic() < deadline:
                        with urlopen(server.origin + "/api/runs", timeout=3) as response:
                            index = json.load(response)
                        if index["runs"] and index["runs"][0]["status"] == "awaiting_approval":
                            break
                        time.sleep(0.05)
                    else:
                        self.fail("Demo never reached approval")
                    endpoint = server.origin + "/api/runs/" + index["runs"][0]["id"]
                    with urlopen(Request(endpoint + "/stop", data=b"", headers={
                        "Origin": server.origin, "X-Accord-Token": index["token"],
                    }), timeout=3) as response:
                        self.assertEqual(response.status, 202)
                    self.assertEqual(process.wait(timeout=5), 2)
                    with urlopen(endpoint, timeout=3) as response:
                        detail = json.load(response)
                    self.assertEqual(detail["run"]["status"], "stopped")
                    self.assertFalse(any(event.get("phase") == "execute" for event in detail["events"]))
                    self.assertFalse(list(folder.glob("*/demo-result.txt")))
                finally:
                    if process.poll() is None:
                        process.terminate()
                        process.wait(timeout=5)
                    server.shutdown()
                    worker.join(timeout=5)

    def assert_workflow(self, origin, folder, process):
        def get(path):
            with urlopen(origin + path, timeout=3) as response:
                return json.load(response)

        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            index = get("/api/runs")
            if index["runs"] and index["runs"][0]["status"] == "awaiting_approval":
                break
            if process.poll() is not None:
                self.fail(f"Demo stopped with code {process.returncode}")
            time.sleep(0.05)
        else:
            self.fail("Demo never reached human approval")

        run = index["runs"][0]
        endpoint = "/api/runs/" + run["id"]
        detail = get(endpoint)
        self.assertEqual(detail["events"][0]["mode"], "human")
        self.assertTrue(Path(detail["events"][0]["project"]).is_relative_to(folder))
        pending = detail["events"][-1]
        self.assertEqual(pending["candidates"], ["builder"])
        rounds = [event for event in detail["events"] if event["kind"] == "plan_round"]
        votes = [event for event in detail["events"] if event["kind"] == "vote_recorded"]
        self.assertEqual([item["round"] for item in rounds], [1, 2])
        self.assertFalse(next(vote for vote in votes if vote["round"] == 1 and vote["agent"] == "reviewer")["approve"])
        self.assertEqual(pending["plan_id"], rounds[-1]["plan_id"])
        self.assertFalse(list(folder.glob("*/demo-result.txt")))

        def approve(plan_id, executor, token):
            request = Request(
                origin + endpoint + "/approve",
                data=json.dumps({"plan_id": plan_id, "executor": executor}).encode(),
                headers={"Content-Type": "application/json", "Origin": origin, "X-Accord-Token": token},
            )
            with urlopen(request, timeout=3) as response:
                return response.status

        for plan_id, executor, token, code in (
            (pending["plan_id"], "builder", "wrong", 403),
            ("old-version", "builder", index["token"], 400),
            (pending["plan_id"], "reviewer", index["token"], 400),
        ):
            with self.assertRaises(HTTPError) as denied:
                approve(plan_id, executor, token)
            self.assertEqual(denied.exception.code, code)
        self.assertFalse(list(folder.glob("*/demo-result.txt")))
        self.assertEqual(approve(pending["plan_id"], "builder", index["token"]), 202)
        with self.assertRaises(HTTPError) as duplicate:
            approve(pending["plan_id"], "builder", index["token"])
        self.assertIn(duplicate.exception.code, (400, 409))
        self.assertEqual(process.wait(timeout=10), 0)

        detail = get(endpoint)
        self.assertEqual(detail["run"]["status"], "review_passed")
        requests = [(event["agent"], event["phase"]) for event in detail["events"] if event["kind"] == "request"]
        self.assertEqual(requests[-2:], [("builder", "execute"), ("reviewer", "review")])
        self.assertEqual(next(folder.glob("*/demo-result.txt")).read_bytes(), b"Hello from Agent Accord!\n")
        with urlopen(origin + endpoint + "/report.txt", timeout=3) as response:
            export = response.read().decode("utf-8")
            self.assertTrue(response.headers["Content-Disposition"].startswith("attachment;"))
        for text in ("审查通过", "共识方案", "执行者　builder", "审查 · reviewer", "参与者　builder、reviewer",
                     "第 1 轮投票 · reviewer", "提出异议", "第 2 轮投票 · reviewer"):
            self.assertIn(text, export)
        self.assertNotIn(str(folder), export)

    def test_export_keeps_public_output_from_incomplete_runs(self):
        def event(kind, **fields):
            return {"kind": kind, "at": "2026-01-01T00:00:00+00:00", **fields}

        events = [
            event("started", task="整理设置", agents=[{"name": "Hermes"}, {"name": "OpenCode"}]),
            event("request", agent="Hermes", phase="discuss"),
            event("delta", agent="Hermes", phase="discuss", text="将由最终回复取代"),
            event("reply", agent="Hermes", phase="discuss", reply={"proposal": "Hermes 的正式方案"}),
            event("request", agent="OpenCode", phase="discuss"),
            event("delta", agent="OpenCode", phase="discuss", text="已收到"),
            event("delta", agent="OpenCode", phase="discuss", text="的预览"),
        ]
        failed = events + [
            event("agent_error", agent="OpenCode", phase="discuss", error="模型暂不可用"),
            event("finished", status="error", error="OpenCode 未完成"),
        ]
        for status, history in (("error", failed), ("interrupted", events), ("running", events)):
            with self.subTest(status=status):
                run = {"status": status, "title": "设置页", "started_at": events[0]["at"]}
                report = text_report(run, history)
                self.assertIn("Hermes 的正式方案", report)
                self.assertNotIn("将由最终回复取代", report)
                self.assertEqual(report.count("已收到的预览"), 1)
                if status == "error":
                    self.assertIn("讨论方案失败 · OpenCode", report)
                    self.assertIn("模型暂不可用", report)
                else:
                    self.assertIn("已收到的部分输出 · OpenCode", report)

    def test_provider_catalog_and_opencode_events(self):
        self.assertEqual(set(PROVIDERS), {"qoder-cn", "workbuddy", "claude", "doubao", "hermes", "opencode", "codex"})
        def output(*parts):
            return "\n".join(json.dumps({"type": "text", "part": {"text": part}}) for part in parts)
        expected = {"proposal": "plan"}
        self.assertEqual(parse_opencode_reply(output('{"proposal":"plan"}')), expected)
        self.assertEqual(parse_opencode_reply(output("I checked the project.", '{"proposal":"plan"}')), expected)
        self.assertEqual(parse_opencode_reply(output('{"proposal":', '"plan"}')), expected)
        with self.assertRaisesRegex(ValueError, "最终回复"):
            parse_opencode_reply(output('{"proposal":"draft"}', "Final text without JSON."))
        with self.assertRaises(ValueError):
            parse_opencode_reply(output('{"proposal":"plan"}') + '\n{"type":"error"}')
        output = "\n".join(json.dumps({"type": "item.completed", "item": item}) for item in [
            {"type": "reasoning", "text": "private"},
            {"type": "agent_message", "text": '{"proposal":"plan"}'},
        ])
        self.assertEqual(codex_result(output), '{"proposal":"plan"}')

    def test_structured_cli_failures_keep_only_the_safe_message(self):
        for parser, kind, error, expected in [
            (parse_opencode_reply, "error", {"name": "ProviderAuthError"},
             "CLI 报告登录或鉴权失败，请检查客户端的 CLI 登录状态"),
            (codex_result, "turn.failed", {"status_code": 401},
             "CLI 报告登录或鉴权失败，请检查客户端的 CLI 登录状态"),
            (codex_result, "turn.failed", {"name": "RateLimitError"},
             "CLI 报告请求被限流"),
        ]:
            with self.subTest(kind=kind, error=error):
                event = {"type": kind, "error": {**error, "message": "private detail"}}
                with self.assertRaises(ValueError) as failure:
                    parser(json.dumps(event))
                self.assertEqual(str(failure.exception), expected)

    def test_live_cli_only_emits_public_text(self):
        def event(kind, **fields):
            return {"type": "stream_event", "event": {
                "type": "content_block_delta", "delta": {"type": kind, **fields},
            }}

        events = [event("thinking_delta", thinking="private"), event("text_delta", text="public")]
        script = f"import sys\nsys.stdin.buffer.read()\nfor line in {events!r}:\n import json\n print(json.dumps(line), flush=True)"
        fragments = []
        read_live([sys.executable, "-c", script], b"prompt", Path.cwd(), 5, None, "stream-json", fragments.append)
        self.assertEqual(fragments, ["public"])

        failure = "import sys; sys.stdin.buffer.read(); sys.stderr.write('AuthenticationError: User not found; private detail'); sys.exit(1)"
        with self.assertRaisesRegex(ValueError, "^CLI 报告登录或鉴权失败，请检查客户端的 CLI 登录状态$"):
            read_live([sys.executable, "-c", failure], b"prompt", Path.cwd(), 5, None, "opencode", fragments.append)

    def test_codex_live_messages_arrive_before_exit(self):
        with tempfile.TemporaryDirectory(prefix="accord-codex-stream-") as directory:
            marker = Path(directory) / "saw-output"
            final = '{"proposal":"final plan"}'
            events = [
                {"type": "item.completed", "item": {"type": "agent_message", "text": "public update"}},
                {"type": "item.completed", "item": {"type": "reasoning", "text": "internal marker"}},
                {"type": "item.completed", "item": {"type": "command_execution", "aggregated_output": "tool output"}},
                {"type": "item.completed", "item": {"type": "agent_message", "text": final}},
            ]
            script = (
                "import json, sys, time\nfrom pathlib import Path\n"
                "sys.stdin.buffer.read()\n"
                f"events = {events!r}\n"
                "print(json.dumps(events[0]), flush=True)\n"
                "deadline = time.monotonic() + 3\n"
                "while not Path(sys.argv[1]).exists() and time.monotonic() < deadline: time.sleep(.01)\n"
                "if not Path(sys.argv[1]).exists(): sys.exit(2)\n"
                "for event in events[1:]: print(json.dumps(event), flush=True)\n"
            )
            fragments = []

            def public_output(text):
                fragments.append(text)
                marker.touch()

            stdout = run_cli([sys.executable, "-c", script, str(marker)], b"prompt", Path.cwd(), 5,
                             kind="codex", on_text=public_output)
            self.assertEqual(fragments, ["public update\n\n", final + "\n\n"])
            self.assertEqual(codex_result(stdout), final)

    def test_dashboard_rejects_missing_cli_and_insufficient_peer_review(self):
        with tempfile.TemporaryDirectory(prefix="accord-test-") as temporary:
            project = Path(temporary).resolve()
            choices = {
                "claude": {"id": "claude", "available": True, "review": True, "label": "Claude", "argv": ["claude"]},
                "hermes": {"id": "hermes", "available": True, "review": False, "label": "Hermes", "argv": ["hermes"]},
                "qoder-cn": {"id": "qoder-cn", "available": False},
            }
            with BoardServer(0, project) as server, patch("dashboard.scan_providers", return_value=choices):
                task = {"title": "A task", "task": "Check one feature", "project": str(project), "execute": True}
                with self.assertRaisesRegex(ValueError, "缺少可调用入口"):
                    server.start_run({**task, "providers": ["claude", "qoder-cn"]})
                with self.assertRaisesRegex(ValueError, "至少两个可审查"):
                    server.start_run({**task, "providers": ["claude", "hermes"]})
                for models in ({"hermes": "--invalid"}, {"codex": "gpt-5"}, ["gpt-5"]):
                    with self.assertRaisesRegex(ValueError, "有效的模型 ID"):
                        server.start_run({**task, "providers": ["claude", "hermes"], "models": models})
                self.assertEqual(list(project.iterdir()), [])

                with patch("dashboard.subprocess.Popen") as launch, patch("dashboard.Thread") as worker:
                    request = {**task, "project": f'"{project}"', "execute": False, "providers": ["claude", "hermes"],
                               "models": {"claude": "sonnet", "hermes": "provider/model"}}
                    run_id = server.start_run(request)
                    settings = project / (run_id + ".local.json")
                    agents = json.loads(settings.read_text(encoding="utf-8"))["agents"]
                    self.assertEqual(agents["Claude"]["model"], "sonnet")
                    self.assertEqual(agents["Hermes"]["model"], "provider/model")
                    process = launch.return_value
                    process.returncode = 2
                    journal = project / (run_id + ".jsonl")
                    server.finish_run(*worker.call_args.kwargs["args"])
                    run, events = read_run(journal)
                    self.assertEqual(run["status"], "error")
                    self.assertEqual(run["project"], str(project))
                    self.assertEqual([event["kind"] for event in events], ["started", "finished"])
                    self.assertEqual(events[0]["project"], str(project))
                    self.assertEqual(events[0]["mode"], "plan")
                    self.assertEqual(events[0]["agents"][1]["model"], "provider/model")
                    self.assertFalse(settings.exists())


if __name__ == "__main__":
    unittest.main()

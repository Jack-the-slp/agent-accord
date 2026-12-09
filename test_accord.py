import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from accord import AccordError, cli_result, main, workflow
from accord_journal import read_events, stop_path


class WorkflowTests(unittest.TestCase):
    def run_case(self, *, dissent=False, wrong_id=False, review_failures=0, blocked=False, execute=True,
                 progress=None, observe=None):
        config = {"agents": {"a": {}, "b": {}}, "executor": "a"}
        report = {"proposals": {}, "rounds": [], "attempts": []}
        calls = []

        def ask(name, phase, data):
            calls.append((name, phase, copy.deepcopy(data)))
            if phase == "discuss":
                return {"proposal": "Create a file"}
            if phase == "revise":
                return {"plan": f"Candidate {len(report['rounds']) + 1}"}
            if phase == "agree":
                return {
                    "plan_id": "incorrect" if wrong_id else data["plan_id"],
                    "approve": not (dissent and name == "b"),
                    "reason": "Concrete vote reason",
                }
            if phase == "execute":
                return {"completed": not blocked, "summary": "Execution details"}
            return {
                "plan_id": data["plan_id"],
                "pass": len(report["attempts"]) > review_failures,
                "findings": "Verify the file contents",
            }

        workflow(config, "Create a file", report, ask, 2, 2, execute, progress or (lambda _: None), observe=observe)
        return report, calls

    def test_agreement_only(self):
        report, calls = self.run_case(execute=False)
        self.assertEqual(report["status"], "agreed")
        self.assertFalse(any(phase == "execute" for _, phase, _ in calls))

    def test_unanimity_and_stale_vote(self):
        events = []
        observe = lambda kind, **values: events.append((kind, values))
        report, calls = self.run_case(dissent=True, observe=observe)
        self.assertEqual(report["status"], "no_agreement")
        self.assertEqual(len(report["rounds"]), 2)
        self.assertFalse(any(phase == "execute" for _, phase, _ in calls))
        self.assertEqual(
            [data for _, phase, data in calls if phase == "revise"][1]["previous_round"]["votes"]["b"]["reason"],
            "Concrete vote reason",
        )
        self.assertEqual([(kind, item["round"]) for kind, item in events], [
            ("plan_round", 1), ("vote_recorded", 1), ("vote_recorded", 1),
            ("plan_round", 2), ("vote_recorded", 2), ("vote_recorded", 2),
        ])
        self.assertFalse(events[-1][1]["approve"])
        self.assertEqual(events[-1][1]["plan_id"], report["rounds"][-1]["plan_id"])
        events.clear()
        with self.assertRaisesRegex(AccordError, "valid vote"):
            self.run_case(wrong_id=True, observe=observe)
        self.assertEqual([kind for kind, _ in events], ["plan_round"])

    def test_independent_review_and_retry(self):
        progress = []
        report, calls = self.run_case(review_failures=1, progress=progress.append)
        self.assertEqual(report["status"], "review_passed")
        self.assertEqual(len(report["attempts"]), 2)
        self.assertEqual(
            [name for name, phase, _ in calls if phase == "review"], ["b", "b"],
        )
        second_execution = [data for _, phase, data in calls if phase == "execute"][1]
        self.assertEqual(second_execution["review_feedback"], {"b": "Verify the file contents"})
        self.assertEqual(second_execution["plan_id"], report["agreement"]["plan_id"])
        stages = [line.split("]", 1)[0] + "]" for line in progress]
        self.assertEqual(list(dict.fromkeys(stages)), [
            "[1/4 Discuss]", "[2/4 Agree]", "[3/4 Execute]", "[4/4 Review]",
        ])
        self.assertTrue(any("applying review fixes" in line for line in progress))

    def test_blocked_execution_skips_review(self):
        report, calls = self.run_case(blocked=True)
        self.assertEqual(report["status"], "execution_blocked")
        self.assertFalse(any(phase == "review" for _, phase, _ in calls))

    def test_review_attempt_limit(self):
        report, _ = self.run_case(review_failures=2)
        self.assertEqual(report["status"], "review_failed")
        self.assertEqual(len(report["attempts"]), 2)

    def test_stop_keeps_current_reply_and_skips_next_agent(self):
        with tempfile.TemporaryDirectory(prefix="accord-stop-") as temporary:
            folder = Path(temporary)
            task = folder / "task.md"
            config = folder / "agents.json"
            journal = folder / "run.jsonl"
            report = folder / "report.json"
            task.write_text("Check a file.", encoding="utf-8")
            config.write_text(json.dumps({"agents": {name: {"argv": ["unused"]} for name in ("a", "b")}}),
                              encoding="utf-8")
            argv = ["accord.py", "--config", str(config), "--task", str(task), "--project", str(folder),
                    "--journal", str(journal), "--report", str(report)]

            def finish_current_call(*args):
                stop_path(journal).touch()
                return {"proposal": "The current reply is preserved."}

            with patch.object(sys, "argv", argv), patch("accord.call_agent", side_effect=finish_current_call) as call:
                self.assertEqual(main(), 2)
            call.assert_called_once()
            events = list(read_events(journal))
            self.assertEqual(events[-1]["status"], "stopped")
            self.assertEqual([event["agent"] for event in events if event["kind"] == "reply"], ["a"])
            self.assertEqual([event["agent"] for event in events if event["kind"] == "request"], ["a"])

    def test_provider_envelopes(self):
        success = {"type": "result", "is_error": False, "result": '{"proposal":"hello"}'}
        self.assertEqual(cli_result(json.dumps(success), "json"), success["result"])
        self.assertEqual(
            cli_result('{"type":"system"}\n' + json.dumps(success), "stream-json"),
            success["result"],
        )
        success["is_error"] = True
        with self.assertRaises(ValueError):
            cli_result(json.dumps(success), "json")

        assistant = {"type": "assistant", "message": {"content": [
            {"type": "thinking", "text": "private"},
            {"type": "text", "text": '{"proposal":"hello"}'},
        ]}}
        result = {"type": "result", "subtype": "success", "result": ""}
        output = "\n".join(map(json.dumps, [assistant, result]))
        self.assertEqual(cli_result(output, "stream-json"), '{"proposal":"hello"}')
        result.update(subtype="error_during_execution", errors=["model_not_found", "private detail"])
        with self.assertRaisesRegex(ValueError, "^CLI 报告模型不可用，请检查当前模型 ID 和账户权限$"):
            cli_result("\n".join(map(json.dumps, [assistant, result])), "stream-json")
        result.update(is_error=True, errors=["Login required", "private detail"])
        with self.assertRaisesRegex(ValueError, "^CLI 报告登录或鉴权失败，请检查客户端的 CLI 登录状态$"):
            cli_result("\n".join(map(json.dumps, [assistant, result])), "stream-json")
        with self.assertRaisesRegex(ValueError, "未返回结果事件"):
            cli_result('{"type":"system"}', "stream-json")


if __name__ == "__main__":
    unittest.main()

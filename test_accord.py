import copy
import json
import unittest

from accord import AccordError, cli_result, workflow


class WorkflowTests(unittest.TestCase):
    def run_case(self, *, dissent=False, wrong_id=False, review_failures=0, blocked=False, execute=True):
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

        workflow(config, "Create a file", report, ask, 2, 2, execute)
        return report, calls

    def test_agreement_only(self):
        report, calls = self.run_case(execute=False)
        self.assertEqual(report["status"], "agreed")
        self.assertFalse(any(phase == "execute" for _, phase, _ in calls))

    def test_unanimity_and_stale_vote(self):
        report, calls = self.run_case(dissent=True)
        self.assertEqual(report["status"], "no_agreement")
        self.assertEqual(len(report["rounds"]), 2)
        self.assertFalse(any(phase == "execute" for _, phase, _ in calls))
        self.assertEqual(
            [data for _, phase, data in calls if phase == "revise"][1]["previous_round"]["votes"]["b"]["reason"],
            "Concrete vote reason",
        )
        with self.assertRaisesRegex(AccordError, "valid vote"):
            self.run_case(wrong_id=True)

    def test_independent_review_and_retry(self):
        report, calls = self.run_case(review_failures=1)
        self.assertEqual(report["status"], "review_passed")
        self.assertEqual(len(report["attempts"]), 2)
        self.assertEqual(
            [name for name, phase, _ in calls if phase == "review"], ["b", "b"],
        )
        second_execution = [data for _, phase, data in calls if phase == "execute"][1]
        self.assertEqual(second_execution["review_feedback"], {"b": "Verify the file contents"})
        self.assertEqual(second_execution["plan_id"], report["agreement"]["plan_id"])

    def test_blocked_execution_skips_review(self):
        report, calls = self.run_case(blocked=True)
        self.assertEqual(report["status"], "execution_blocked")
        self.assertFalse(any(phase == "review" for _, phase, _ in calls))

    def test_review_attempt_limit(self):
        report, _ = self.run_case(review_failures=2)
        self.assertEqual(report["status"], "review_failed")
        self.assertEqual(len(report["attempts"]), 2)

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


if __name__ == "__main__":
    unittest.main()

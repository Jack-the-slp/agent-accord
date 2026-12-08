"""Deterministic stand-in for an agent, used by the public quick start."""

import json
import sys
from pathlib import Path


def respond(request, role):
    artifact = Path("demo-result.txt")
    phase = request["phase"]
    if phase == "discuss":
        return {"proposal": f"{role}: create a UTF-8 file with one exact greeting line."}
    if phase == "revise":
        return {"plan": "Create demo-result.txt with exactly one UTF-8 line: Hello from Agent Accord!"}
    if phase == "agree":
        return {"plan_id": request["plan_id"], "approve": True, "reason": "The output is exactly specified."}
    if phase == "execute":
        try:
            with artifact.open("x", encoding="utf-8", newline="\n") as output:
                output.write("Hello from Agent Accord!\n")
        except FileExistsError:
            return {"completed": False, "summary": "demo-result.txt already exists."}
        return {"completed": True, "summary": "Created demo-result.txt."}
    valid = artifact.is_file() and artifact.read_bytes() == b"Hello from Agent Accord!\n"
    return {
        "plan_id": request["plan_id"],
        "pass": valid,
        "findings": "Checked the exact UTF-8 bytes." if valid else "The file is missing or differs.",
    }


if __name__ == "__main__":
    request = json.loads(sys.stdin.buffer.read())
    sys.stdout.buffer.write(json.dumps(respond(request, sys.argv[1])).encode("utf-8"))

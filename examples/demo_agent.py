"""Deterministic stand-in for an agent, used by the public quick start."""

import json
import sys
from pathlib import Path


def respond(request, role):
    artifact = Path("demo-result.txt")
    phase = request["phase"]
    if phase == "discuss":
        if role == "reviewer":
            return {"overview": "交付只有一行文字，适合用精确比对来验收。",
                    "proposal": "读取生成的文件，检查文字内容、UTF-8 编码和末尾换行。"}
        return {"overview": "建议生成一份只有一行问候语的文本文件。",
                "proposal": "1. 创建 UTF-8 文件 demo-result.txt。\n2. 写入指定问候语和一个换行。"}
    if phase == "revise":
        if not request.get("previous_round"):
            return {"overview": "先定下交付文件名和问候语。",
                    "plan": "创建 UTF-8 文件 demo-result.txt，写入 Hello from Agent Accord!。"}
        return {"overview": "由一名 Agent 生成文件，再由另一名 Agent 验收。",
                "plan": "1. 创建 UTF-8 文件 demo-result.txt。\n2. 写入 Hello from Agent Accord! 并换行。\n3. 审查者读取文件并逐字节核对。"}
    if phase == "agree":
        complete = "并换行" in request["plan"]
        approve = role != "reviewer" or complete
        if not approve:
            reason = "方案遗漏了文件末尾的换行要求，请补充具体的验收方法。"
        elif complete:
            reason = "文件名、内容和验收方法都已明确。"
        else:
            reason = "文件名和问候语都写清楚了。"
        return {"plan_id": request["plan_id"], "approve": approve, "reason": reason}
    if phase == "execute":
        try:
            with artifact.open("x", encoding="utf-8", newline="\n") as output:
                output.write("Hello from Agent Accord!\n")
        except FileExistsError:
            return {"completed": False, "summary": "文件 demo-result.txt 已存在。"}
        return {"completed": True, "summary": "已生成文件 demo-result.txt。"}
    valid = artifact.is_file() and artifact.read_bytes() == b"Hello from Agent Accord!\n"
    return {
        "plan_id": request["plan_id"],
        "pass": valid,
        "findings": "已逐字节核对，内容、编码和换行均符合方案。" if valid else "未找到文件，或文件内容与方案不符。",
    }


if __name__ == "__main__":
    request = json.loads(sys.stdin.buffer.read())
    sys.stdout.buffer.write(json.dumps(respond(request, sys.argv[1])).encode("utf-8"))

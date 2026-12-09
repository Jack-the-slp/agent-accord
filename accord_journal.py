"""Local append-only run history and human decisions."""

import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def approval_path(path):
    return path.with_suffix(".approval.json")


def stop_path(path):
    return path.with_suffix(".stop")


class RunStopped(Exception):
    pass


def read_events(path):
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            if not line.endswith("\n"):
                break  # The writer may still be appending this event.
            event = json.loads(line)
            if isinstance(event, dict):
                yield event


class Journal:
    def __init__(self, path):
        self.path = path
        self.stream = path.open("x", encoding="utf-8", newline="\n")

    def emit(self, kind, **values):
        self.stream.write(json.dumps({"kind": kind, "at": timestamp(), **values}, ensure_ascii=False) + "\n")
        self.stream.flush()

    def check_stop(self):
        if stop_path(self.path).is_file():
            raise RunStopped

    def wait_for_executor(self, agreement, candidates, timeout):
        expires_at = time.time() + timeout
        self.emit("approval_required", **agreement, candidates=candidates, expires_at=expires_at)
        deadline = time.monotonic() + timeout
        while True:
            self.check_stop()
            try:
                decision = json.loads(approval_path(self.path).read_text(encoding="utf-8"))
            except (FileNotFoundError, ValueError):
                decision = {}
            accepted_at = decision.get("approved_at") if isinstance(decision, dict) else None
            if accepted_at is None and isinstance(decision, dict) and isinstance(decision.get("at"), str):
                try:
                    accepted_at = datetime.fromisoformat(decision["at"]).timestamp()
                except ValueError:
                    pass
            if (
                isinstance(decision, dict)
                and decision.get("plan_id") == agreement["plan_id"]
                and decision.get("executor") in candidates
                and type(accepted_at) in (int, float)
                and accepted_at < expires_at
            ):
                executor = decision["executor"]
                self.emit("approved", plan_id=agreement["plan_id"], executor=executor)
                return executor
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            time.sleep(min(0.25, remaining))

    def close(self):
        self.stream.close()


def record_approval(path, plan_id, executor):
    destination = approval_path(path)
    pending = None
    ended = False
    for event in read_events(path):
        if event["kind"] == "approval_required":
            pending = event
        elif event["kind"] in ("approved", "finished"):
            ended = True
    approved_at = time.time()
    if ended or not pending or pending["expires_at"] <= approved_at or stop_path(path).is_file():
        raise ValueError("该运行当前无法批准执行")
    if plan_id != pending["plan_id"] or executor not in pending["candidates"]:
        raise ValueError("方案版本或执行者已经变化，请刷新后重试")
    # Exclusive creation makes two simultaneous clicks resolve to one decision.
    with destination.open("x", encoding="utf-8") as stream:
        json.dump({"plan_id": plan_id, "executor": executor, "at": timestamp(), "approved_at": approved_at},
                  stream, ensure_ascii=False)
        stream.flush()
        os.fsync(stream.fileno())

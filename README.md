# Agent Accord

**Discuss → Agree → Execute → Review**

Agent Accord is a local command-line coordinator for AI agents working on the same software task. Give it a project brief once. It relays proposals and objections, asks every agent to vote on the same version of the plan, and records the outcome. When execution is enabled, a designated agent implements the agreed plan and its peers check the actual result.

Agent Accord 是一个本地运行的多 Agent 协作工具。把同一个任务交给几个 Agent，它们会自动交换方案和异议。所有 Agent 同意同一版方案后，可以由一个 Agent 执行，再让其他 Agent 按验收标准检查结果。

## Quick start / 快速开始

Requires Python 3.10 or newer. The demo uses two deterministic local stand-ins and needs no API key, model account, or dependency installation. Run from the repository root.

```sh
git clone https://github.com/Jack-the-slp/agent-accord.git
cd agent-accord
python accord.py --config examples/demo.json --task examples/task.md --report plan.report.json
python accord.py --config examples/demo.json --task examples/task.md --report execution.report.json --execute
```

The first run ends with `agreed`. The second creates `demo-result.txt` and ends with `review_passed` after the reviewer checks its exact bytes. Reports are written locally. Supply a new report path on each run. The example executor also refuses to overwrite an existing result file.

第一个命令仅讨论并保存共识，第二个命令走完执行和审查。报告保留候选方案、逐个投票、异议和审查结果。把 `--task` 换成自己的 UTF-8 Markdown 任务说明，把 `--project` 指向工作区，即可使用自己的 Agent 配置。

## Connect agents / 接入 Agent

Each adapter is an argument array for a local command. The runner writes a UTF-8 JSON request to stdin and expects a JSON reply on stdout. Choose `text` for a direct response, `json` for a provider object with a `result` field, or `stream-json` for a JSONL stream with a final `result` event. Use absolute script paths if the project directory differs from the directory containing the adapter.

```json
{
  "agents": {
    "agent-a": {
      "argv": ["python", "/absolute/path/to/agent-a-wrapper.py"],
      "output": "text",
      "execute_argv": ["python", "/absolute/path/to/agent-a-executor.py"]
    },
    "agent-b": {
      "argv": ["python", "/absolute/path/to/agent-b-wrapper.py"],
      "output": "text"
    }
  },
  "executor": "agent-a"
}
```

### Qoder CN and WorkBuddy AI / 首批接入目标

Both have headless command-line routes. These are integration starting points. This release was verified with local stand-ins and simulated CLI responses. Live provider sign-in, model calls and desktop-session reuse still need verification.

| Client | Command-line route |
| --- | --- |
| Qoder CN | Qoder CN CLI, `qoderclicn`. Check login with `qoderclicn status -o json`. The documented headless form reads stdin with `qoderclicn -p -o stream-json`. Check your CLI version's tool and permission options before configuring it. [Qoder CN CLI](https://qoder.com.cn/cli) · [Headless integration reference](https://github.com/openagents-org/openagents/blob/main/docs/agents/qoder.md) |
| WorkBuddy AI | Tencent's CodeBuddy Code engine. The published CLI is `codebuddy`. A WorkBuddy distribution may also bundle the engine. Check login, region and available flags for the binary you use. The published CLI can read stdin with `codebuddy -p --output-format stream-json --verbose`. [CodeBuddy](https://www.codebuddy.ai/) · [WorkBuddy integration reference](https://github.com/openagents-org/openagents/blob/main/docs/agents/codebuddy.md) |

Use the `stream-json` output mode for these command forms. Agent Accord starts a subprocess per call and carries the required negotiation context in its prompts. Account authentication stays with the provider CLI.

Use trusted commands and a disposable worktree for execution. Set the provider's own filesystem, shell, and network permissions for planning and review, and configure a separate `execute_argv` for write access where available. Agent Accord coordinates roles and checks response format. Provider tools supply isolation and actual execution. Model requests can send the brief and prior replies to configured providers, so keep secrets and private material out of those inputs.

## How it works

| Terminal stage | What happens |
| --- | --- |
| `[1/4 Discuss]` · 讨论 | Agents submit independent proposals. |
| `[2/4 Agree]` · 达成共识 | Draft, vote and revise within the round limit. Every agent, including the drafter, votes on the same SHA-256 version of the plan. |
| `[3/4 Execute]` · 执行 | With `--execute`, the designated agent implements the unanimously approved plan. |
| `[4/4 Review]` · 审查 | Peers check the actual result. Rejected reviews return to stage 3 for fixes until all peers pass or the attempt limit is reached. |

The terminal also shows the round or attempt number, the active agent, and whether there were objections or review findings. The report contains the details.

`--rounds` defaults to 3, `--attempts` to 2, and `--timeout` to 180 seconds per call. No agreement, incomplete execution, and failed review have explicit final statuses. Exit code 0 means agreement in planning mode or a passed review in execution mode. Exit code 2 reports an unresolved outcome, and 1 reports an agent error or interruption.

[Architecture and adapter protocol](ARCHITECTURE.md)

## License

[MIT](LICENSE). Agent Accord draws on the public ideas of agent messaging in [hcom](https://github.com/aannoo/hcom) and structured deliberation in [Argue](https://github.com/onevcat/argue).

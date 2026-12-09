# Agent Accord

**Discuss → Agree → Execute → Review**

Agent Accord is a local command-line coordinator for AI agents working on the same software task. Give it a project brief once. It relays proposals and objections, asks every agent to vote on the same version of the plan, and records the outcome. When execution is enabled, a designated agent implements the agreed plan and its peers check the actual result.

Agent Accord 是一个本地运行的多 Agent 协作工具。把同一个任务交给几个 Agent，它们会自动交换方案和异议。所有 Agent 同意同一版方案后，可以由一个 Agent 执行，再让其他 Agent 按验收标准检查结果。

## 本地看板 / Dashboard

![看板流程：讨论、达成共识、人工拍板、执行与审查](docs/workflow.png)

安装 Python 3.10 或更新版本后，在终端运行下面三行。已下载并解压源码时，直接在源码目录运行最后一行。离线演示只用 Python 标准库，无需安装依赖、登录模型账号或准备项目。

```sh
git clone https://github.com/Jack-the-slp/agent-accord.git
cd agent-accord
python dashboard.py --demo --open
```

默认地址是 `http://127.0.0.1:8765/`。如果没有自动打开浏览器，访问终端打印的地址。默认端口被占用时，可以运行 `python dashboard.py --demo --open --port 0`，让系统选择空闲端口。按 Ctrl+C 停止看板。

也可以运行 `python dashboard.py`，再从看板点 **运行离线演示**。演示会自动推进到「等待你拍板」。在方案区查看当前轮次、各 Agent 的投票和审批剩余时间，选定执行 Agent 后点 **开始干活**。如果有多轮候选方案，可以回看旧轮次及异议。聊天记录接着显示执行和审查结果。左侧可切换历史运行，聊天可按阶段和 Agent 筛选。**Agent 进度**会显示每位参与者的阶段状态，点击已产生记录的状态可跳到对应消息。

### 用自己的 Agent 运行

离线演示已验证讨论、投票、人工拍板、执行和独立审查。各真实账号的端到端协作仍待分别验收。

在看板点 **新建协作 · 选择 Agent**。看板检查本机可用命令、Windows 安装记录和豆包的火山方舟配置。勾选至少两个可调用的 Agent，填写本机项目文件夹、任务名称和任务说明，再点 **开始讨论**。选中至少两个标有「可执行和审查」的 Agent，表单会提供「达成共识后，等我指定执行 Agent」选项。其余组合可完成讨论与投票。实际模型调用由使用者点击后发起，使用各自的既有登录和额度。

项目文件夹可以从最近运行过的项目中选择，也可以粘贴完整路径。Windows 资源管理器的「复制文件地址」生成的带双引号路径可以直接粘贴。

如果 Qoder CN 只检测到桌面端，可以从卡片打开中国区官方 CLI 安装说明。安装 `qoderclicn` 后，在看板点 **重新扫描**，已填写的任务和模型设置会保留。

勾选 Agent 后可分别填写其 **模型 ID**，留空使用该客户端的默认模型。OpenCode 和 WorkBuddy 支持点击 **读取模型列表**，按服务商或模型名称筛选，再从本机 CLI 返回的目录选择。读取目录不发送任务，模型权限由服务商确认。豆包使用火山方舟的模型 ID 或 Endpoint ID。开始讨论后，参与列表会显示每个 Agent 是否已启动、正在处理、已回复或失败。支持增量文本的接口会在讨论区更新公开回复；Codex CLI 会在每条公开消息完成时更新。其余接口在整次回复完成后显示正文。讨论区还会显示 Agent 提供的依据与取舍、投票理由和审查意见。

任务结束后可以点击 **沿用设置再讨论**，在提交前修改任务、Agent 或模型。看板会重新扫描当前可用的入口，并把重试记为一次新的运行。OpenCode 登录异常时，可在终端执行 `opencode auth login`，为所选模型的服务商重新授权。早期记录若缺少项目目录，需在提交前补填。点击 **下载协作记录** 可保存本地文本报告，其中包含任务、共识方案、执行者、已记录的回复和审查结果。运行失败或中断时，报告也会保留有记录的 Agent 错误和已收到的部分回复。

运行期间可以点 **停止协作**。如果正在等待拍板，运行会结束。如果 Agent 已在处理，则等它返回或超时，然后停止后续调用。已收到的回复和已经写入项目的变更会保留。

如果协作进程意外退出，看板会标记 **已中断**，保留之前的回复和投票。你仍可以下载记录，或用 **沿用设置再讨论** 创建新一轮协作。

也可以从命令行启动同一流程。

1. 将 [接入配置示例](examples/providers.example.json) 另存为 `agents.local.json`。留下已经配置的 Agent。拍板执行至少需要一名可执行 Agent 和一名能独立审查的同伴。
2. 在一个终端运行 `python dashboard.py`。默认观察仓库下的 `.accord/` 目录。
3. 在另一个终端提交任务。把项目路径和任务说明替换成自己的值，新的运行使用新的日志名。

```sh
python accord.py --config agents.local.json --task task.md --project /path/to/project --title "My task" --report .accord/task-01.report.json --journal .accord/task-01.jsonl --await-approval
```

Use `--await-approval` to pause after unanimous agreement and choose the executor in the browser. Use `--journal` by itself to observe a planning-only run. The default time window to approve is one hour, configurable with `--approval-timeout`. The dashboard listens on loopback and stores its chat history and decisions in the selected local folder. Share only an exported report you intend to disclose.

## Command-line demo / 命令行演示

Run from the repository root. Both demos use two deterministic local stand-ins.

```sh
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

### Provider adapters / 官方接入

Use `{"provider":"claude","can_execute":true}` instead of a custom `argv` to use a built-in adapter. Each CLI uses its own login and subscription. The task and relevant prior replies travel via the provider's documented command or API. The dashboard's **新建协作 · 选择 Agent** view scans commands, Windows app registration and environment configuration. Detection only verifies that an entry point exists. Live login and model calls need separate verification.

| Client | Configuration key | Official entry point and roles |
| --- | --- | --- |
| Qoder CN | `qoder-cn` | `qoderclicn`, with separate planning and edit permissions. Discuss, vote, review or opt in to execution. [Qoder CN CLI](https://qoder.cn/cli) |
| WorkBuddy AI | `workbuddy` | Tencent CodeBuddy Code CLI `codebuddy`. Discuss, vote, review or opt in to execution. [CodeBuddy CLI](https://www.codebuddy.cn/cli) |
| Claude Code | `claude` | Anthropic `claude -p`. Discuss, vote, review or opt in to execution. [Headless mode](https://code.claude.com/docs/en/headless) |
| Codex CLI | `codex` | OpenAI `codex exec --json`. Discuss, vote, review or opt in to execution. [Non-interactive mode](https://developers.openai.com/codex/noninteractive) |
| 豆包 | `doubao` | Volcengine Ark Chat Completions. Set `ARK_API_KEY` in the environment and set `ARK_MODEL_ID` or the adapter's `model`. Discuss and vote. [Ark Chat API](https://www.volcengine.com/docs/82379/1494384) |
| Hermes Agent | `hermes` | `hermes chat --query-file - --oneshot` using the locally configured provider. Discuss and vote. [CLI reference](https://hermes-agent.nousresearch.com/docs/reference/cli-commands) |
| OpenCode | `opencode` | `opencode run --format json --file` with local permissions. Discuss, vote, review or opt in to execution. [CLI reference](https://opencode.ai/docs/cli/) · [Permissions](https://opencode.ai/docs/permissions/) |

Optional `command` overrides only the executable prefix, for example `["node", "/absolute/path/to/codebuddy-lite-wb.mjs"]` if your WorkBuddy distribution includes and supports that CLI entry point. Use providers you are authorized to use. For browser- or app-only products, keep the adapter configuration limited to documented interfaces. The dashboard can detect an Antigravity CLI on PATH and displays it as paused.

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

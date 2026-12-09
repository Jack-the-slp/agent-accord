# Architecture

Agent Accord has one orchestrator, an adapter per agent, a shared project directory, a local run journal, and a browser dashboard. The orchestrator owns state transitions. Agents propose, vote, implement, and review through a small JSON protocol. The dashboard reads the local journal and can record a human execution decision for the exact approved plan.

```mermaid
flowchart TD
    A["Task brief and agent config"] --> D["Discuss · independent proposals"]
    D --> P["Draft candidate · hash exact plan"]
    P --> V["Agree · every agent votes on the same plan"]
    V -->|Objections and rounds remaining| P
    V -->|Rounds exhausted| N["Report unresolved objections"]
    V -->|Unanimous| G{"Run mode"}
    G -->|Plan only| S["Save agreed plan"]
    G -->|Human approval| H["Wait for the user to pick an agent and approve"]
    H -->|Approved plan and eligible agent| E["Execute · one designated agent"]
    H -->|Expired| T["Stop before execution"]
    G -->|Explicit CLI execution| E
    E -->|Blocked| B["Report incomplete execution"]
    E -->|Completed| R["Review · peers inspect the result"]
    R -->|Findings and attempts remaining| E
    R -->|All reviewers pass| F["Report acceptance"]
    R -->|Attempts exhausted| X["Report failed review"]
```

## Process contract

The adapter receives one UTF-8 JSON object on stdin, ending at EOF. Each request includes `instruction`, `phase`, `task`, and `requirement`. Additional fields are listed below. The provider's output mode supplies one reply object. Markdown code fences around the reply are accepted.

| Phase | Additional input | Reply object fields |
| --- | --- | --- |
| `discuss` | None | `proposal` string |
| `revise` | `proposals` for the first round, `previous_round` for later rounds | `plan` string |
| `agree` | `plan_id`, `plan` | `plan_id` string, `approve` boolean, `reason` string |
| `execute` | `plan_id`, `plan`, `review_feedback` | `completed` boolean, `summary` string |
| `review` | `plan_id`, `plan`, `execution` | `plan_id` string, `pass` boolean, `findings` string |

Agent order comes from the configuration. The drafting role rotates each round. Calls are serial, and all participants receive the same text for a vote. An execution retry keeps the approved plan fixed and uses only the latest failing findings. Each reviewer checks the shared project directly with its configured read access. The selected executor has no review vote on its own work.

## Dashboard and approval

- The runner appends requests, public text fragments when the provider supports them, structured replies, agent errors and run outcomes to a local UTF-8 JSONL journal. The board polls for updates and derives per-agent activity from the latest request and its outcome. Each candidate round has a plan ID, and the runner records votes for that round only after it validates the vote against the exact candidate. The board shows the original plan and reasoning for each round.
- A dashboard launch names providers from the detected catalog and supplies optional model IDs, a task and an existing local project path. The server validates model IDs for selected providers, resolves executables from local discovery, starts the runner, and keeps one dashboard-started run per project active at a time. The browser does not supply executable arguments or credentials.
- With `--await-approval`, unanimous agent approval leads to a human decision. The board shows the deadline and sends the plan ID and selected executor back to the local server. The server checks the origin, request token, plan version, deadline and eligible executor list before writing one exclusive decision file. The runner verifies that record before it performs any execution call, including a decision received before the deadline and observed on the final poll.
- A stop request uses the same local request checks and creates a marker beside the journal. The runner checks it while waiting for approval and between provider calls. A call in progress can finish or reach its own timeout. The runner preserves earlier events and project changes and records the stopped outcome.
- Provider presets use documented CLI or API routes and leave authentication with the provider. An execution candidate requires write capability and at least one different peer capable of inspecting the project. Advisory-only providers can propose and vote without being counted as project reviewers.

## State and boundaries

- The plan ID is the SHA-256 of the UTF-8 plan shown to voters. A missing vote, wrong plan ID, timeout, provider error, or malformed reply ends the run with an error report.
- A complete report includes the proposals, candidate versions, votes, agreed plan, execution summaries, and reviews collected so far. Reports use exclusive creation to preserve existing files. A stopped run keeps completed stages when the process can handle the interruption.
- Adapter output is parsed as data. The program invokes only commands from the trusted local configuration with no explicit command shell. The adapter itself determines its project access and what its provider receives. Raw provider stderr is kept out of the report.
- Agent Accord does not commit, push, or deploy project changes. An interrupted or unsuccessful execution can leave working files modified. Review those files and the report in the worktree before continuing.
- The runner writes its final report at exit and flushes journal events as they occur. A stopped process can leave readable history. It cannot be resumed from the journal. Vendor desktop sessions remain managed by their own applications.

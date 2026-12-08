# Architecture

Agent Accord has one orchestrator, an adapter per agent, a shared project directory, and a local run report. The orchestrator owns state transitions. Agents propose, vote, implement, and review through a small JSON protocol. Both CLI and model behavior can differ by provider, so the process boundary lets integrators use their own tools without modifying the orchestrator.

```mermaid
flowchart TD
    A["Task brief and agent config"] --> D["Discuss · independent proposals"]
    D --> P["Draft candidate · hash exact plan"]
    P --> V["Agree · every agent votes on the same plan"]
    V -->|Objections and rounds remaining| P
    V -->|Rounds exhausted| N["Report unresolved objections"]
    V -->|Unanimous| G{"Execution enabled?"}
    G -->|No| S["Save agreed plan"]
    G -->|Yes| E["Execute · one designated agent"]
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

## State and boundaries

- The plan ID is the SHA-256 of the UTF-8 plan shown to voters. A missing vote, wrong plan ID, timeout, provider error, or malformed reply ends the run with an error report.
- A complete report includes the proposals, candidate versions, votes, agreed plan, execution summaries, and reviews collected so far. Reports use exclusive creation to preserve existing files. A stopped run keeps completed stages when the process can handle the interruption.
- Adapter output is parsed as data. The program invokes only commands from the trusted local configuration with no explicit command shell. The adapter itself determines its project access and what its provider receives. Raw provider stderr is kept out of the report.
- Agent Accord does not commit, push, or deploy project changes. An interrupted or unsuccessful execution can leave working files modified. Review those files and the report in the worktree before continuing.
- The first version keeps run state in memory and writes it at exit. Resuming a crashed run, managing vendor GUI sessions, and proving reviewer assertions independently of the adapter are outside this version's capabilities.

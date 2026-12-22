# Roadmap advice (`howlplane roadmap`)

`howlplane roadmap` asks HowlProject what to work on next and checks the answer. It reads. It starts no task, writes no file, ledger entry, reservation or queue, and never follows a link or instruction found in the roadmap.

It needs HowlProject 1.3.0 or later. The command first ships in HowlPlane 0.2.0; releases up to 0.1.1 do not have it.

## Why it exists

The control plane is frozen except for defects seen in real work (`CONTROL_PLANE.md`, section 1.1). `work_next_item` already reads the roadmap as prose, so nothing checked which publication, project or task that text described. This command does, and task selection stays as it was.

## Usage

```text
howlplane roadmap [--workspace PATH] [--project ID] [--task ID] [--for-assignee ID] [--repo PATH] [--revision SHA] [--json]
```

| Option | Meaning |
| --- | --- |
| `--workspace` | The HowlProject workspace. Falls back to `HOWLPROJECT_WORKSPACE`. There is no default path. |
| `--project`, `--task` | Limit the answer. Without a project you get every project and no handoff. |
| `--repo` | Read the project from that checkout's `.howlproject` file, and report whether the checkout owns the task. |
| `--for-assignee` | Leave out work held by someone else. |
| `--revision` | Read one commit, published or not. An unpublished commit is a preview and is never selectable. |
| `--json` | Print a `howl.result/v1` envelope, for roadmap errors too. A mistyped option gets HowlPlane's usual usage message on stderr. |

```bash
howlplane roadmap --workspace ~/plans --repo . --json | jq .data.handoff
```

## The handoff

| Field | Answers |
| --- | --- |
| `action`, `project`, `task`, `title` | What to do next, and which project owns it. For `unblock` the owner can be another project. |
| `reasons`, `tied_with` | Why this task, and which tasks ranked equally. |
| `item` | The full record, with `acceptance` (how to verify completion), `blocked_by`, notes and links. |
| `blockers` | What holds up the project. |
| `repository` | With `--repo`, whether that checkout owns the task. |
| `selectable`, `not_selectable` | Whether the task may be proposed, and if not, why. |

`data.projects` holds HowlProject's own rows, unchanged. `data.revision` is the pin. Quote it when you hand the task to someone else.

`selectable: true` means the task may be proposed. It never grants permission to run it. The reasons against are:

| Code | Cause |
| --- | --- |
| `preview` | The commit is not the published plan. |
| `incomplete_history` | The workspace copy is shallow, so dates and provenance are missing. |
| `no_eligible_work` | The action is `wait` or `plan`, or the requested task is complete. |
| `blocked` | The task is blocked, waiting or in review. |
| `assigned` | Someone other than `--for-assignee` holds it. |
| `repository_mismatch` | The `--repo` checkout does not own it. |
| `native_backlog_exception` | It belongs to HowlPlane, which keeps choosing from `issues.md` and `improvements.md` until the recorded cutover. |

## Results

Exit status is 0 for a complete answer, including `wait`, `unblock` and `plan`, and 1 for everything else. It is never 2, which HowlPlane reserves for a decision that awaits a person.

| Status | Error codes |
| --- | --- |
| `ok`, or `partial` when history is incomplete | none |
| `needs_input` | `WORKSPACE_REQUIRED`, `INVALID_SELECTOR`, `PROJECT_MISMATCH`, `PROJECT_UNKNOWN`, `TASK_UNKNOWN` |
| `unavailable` | `HOWLPROJECT_UNAVAILABLE`, `HOWLPROJECT_INCOMPATIBLE` |
| `blocked` | `PUBLICATION_MOVED`: the plan changed during all three attempts. Run it again. |
| `failed` | `PRODUCER_REFUSED`, `PRODUCER_TIMEOUT`, `PRODUCER_OUTPUT_TOO_LARGE`, `OUTPUT_INVALID` |

## How the read is checked

1. `howlproject` is found through `HOWLPROJECT_BIN`, `PATH`, the Howl release directory, then `~/.local/bin`. Its descriptor must name the right component, version, flags and output schema.
2. The published plan is read once, and its commit becomes the pin. Every later read names that commit, and HowlProject refuses it if the publication has moved. The command then starts again, at most three times.
3. Every document must match the schemas in `contracts/howlproject/` and the request that was made. Duplicate keys and `NaN` are refused.
4. Each roadmap read has a 120 second limit, 16 MiB of output and 64 KiB of errors. The descriptor read has 15 seconds. The whole process group is ended when a call returns or reaches a limit.
5. Text output removes control characters. JSON output keeps the producer's text unchanged, so treat it as data.

`contracts/howlproject/SOURCE.md` names the commit the schemas came from.

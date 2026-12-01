# Persistent research threads

A thread is a research question that keeps working after the request that
created it returns. It plans its own sub-queries, runs them in parallel, reads
the sources, and writes a cited answer. Every stage is a committed SQLite row,
so a killed process loses at most the subtasks that were in flight.

Threads are the "agent manager" pattern: the client spawns work, polls it,
changes its mind mid-flight, and collects the result later.

## Lifecycle

```text
queued -> planning -> executing -> validating -> synthesizing -> completed
              |            |
              +-> paused <-+          (resumable)
              +-> cancelled           (terminal)
              +-> failed              (terminal)
```

A **pause** is not a cancel. The plan and every completed node survive, and
`jiro thread resume` (or a server restart) continues from the next unfinished
node. A **cancel** is terminal: unfinished nodes are marked `skipped`, and the
completed ones stay readable.

## CLI

```bash
jiro thread "Research top 5 competitors"   # spawn and wait for the answer
jiro thread spawn "..." --detach           # persist and return immediately
jiro thread status <id>                    # stage, progress, pending steering
jiro thread steer <id> "add query: pricing pressure in India"
jiro thread steer <id> "narrow to India only"
jiro thread steer <id> "stop and return what you have"
jiro thread kill <id>                      # pause; resume later
jiro thread kill <id> --hard               # cancel permanently
jiro thread resume <id>                    # continue from the last done node
jiro thread result <id>                    # answer, or the partial answer
jiro thread list                           # newest first
```

`jiro thread "..."` runs the thread in the current process, so it works without
a server. `--detach` only writes the row; a running `jiro serve` sweeps queued
threads and picks them up.

Set `JIRO_THREAD_OWNER` to operate on an authenticated key's namespace. With no
owner, commands use the anonymous/system namespace, which is what a local
single-user install uses.

## REST

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/threads` | Create a thread (`question`, optional `token_budget`, `start`) |
| `GET` | `/threads` | List threads (`state`, `limit`) |
| `GET` | `/threads/{id}` | Status, progress and pending steering |
| `GET` | `/threads/{id}/result` | Answer plus citations |
| `POST` | `/threads/{id}/steer` | `{"instruction": "...", "action": "auto"}` |
| `POST` | `/threads/{id}/pause` | Stop at the next boundary, keep the work |
| `POST` | `/threads/{id}/resume` | Queue a paused thread again |
| `POST` | `/threads/{id}/cancel` | Terminal cancel |

Identity comes from the authenticated key. There is no `owner_key_id`
parameter, so a caller cannot read or steer another key's thread.

## MCP

The `research_thread` tool creates and inspects threads:

```json
{"action": "create", "question": "Research top 5 competitors"}
```

Creation returns a `threadId` and a `taskId`. The task is the durable runtime
task that drives the thread, so the standard Tasks extension works:

- `tasks/get` with `taskId` — poll; the payload also carries the thread's
  stage and progress under `thread`.
- `tasks/update` with `inputResponses` — steer. Each entry may be a string or
  `{"instruction": "...", "action": "add_source"}`.
- `tasks/cancel` with `taskId` — cancel the thread permanently.

`research_thread` also accepts `status`, `steer`, `result`, `pause`, `resume`,
`cancel` and `list` directly, which is convenient from a client that does not
implement the Tasks extension.

## Steering grammar

Steering is deterministic and offline. It has to apply in milliseconds while the
thread runs, and a wrong guess would silently change the research question.

| Phrase | Action |
|---|---|
| `add source https://…` | Fetch one more URL |
| `add query: …` / `search for …` | Run one more sub-query |
| `narrow to India only` / `focus on …` | Append a qualifier to pending queries |
| `stop and return what you have` | Finish with the work already done |
| `pause` | Pause at the next boundary |
| `cancel` | Terminal cancel |
| anything else | Recorded as a note in the method section |

An explicit `action` may be supplied by a UI. It is validated, not trusted:
`add_source` without an `http(s)` URL is rejected.

## Restart semantics

The runtime already recovers the task that drives a thread. Threads add three
things the task store cannot express:

1. **Resume from the last completed node.** Query nodes are keyed by their
   planned query id and fetch nodes by URL, so re-planning after a restart does
   not duplicate work.
2. **A lease per thread.** `run()` atomically claims a lease before executing
   and renews it with a heartbeat. Two processes cannot drive one thread; the
   second gets `already_running: true`.
3. **A startup sweep.** `resume_on_start` requeues threads that are not terminal
   and whose runtime task is gone. Under the default
   `assume_exclusive_on_start: true`, a lease held by another instance is
   treated as stale at startup. Set it to `false` when several processes share
   one database and let the lease expire instead.

A paused thread is resumed on restart only when it opted in with
`resume_on_start`. A deliberate `jiro thread kill` sets that flag, so the
restart-resume acceptance path works; `--hard` does not.

## Storage

Three additive tables. Nothing existing is touched, and `CREATE TABLE IF NOT
EXISTS` runs on connect, so there is no migration step for existing databases.

```text
research_threads           question, state, stage, plan, result, lease, budget
research_thread_nodes      query/fetch subtasks, status, attempts, result
research_thread_steering   instructions, parsed action, applied flag
```

## Configuration

```yaml
threads:
  enabled: true
  auto_start: true
  resume_on_start: true
  assume_exclusive_on_start: true
  max_concurrent_queries: 4
  max_concurrent_fetches: 4
  max_results_per_query: 8
  max_sources: 12
  max_nodes: 40
  lease_ttl_seconds: 120
  default_token_budget: 20000
  max_token_budget: 200000
  max_instruction_chars: 2000
  max_pending_steering: 20
  max_answer_chars: 20000
  stage_timeout_seconds: 90
  sweep_interval_seconds: 30
```

Every value is clamped at construction. A bad thread config disables threads
and is logged; it never prevents the API from serving search.

## Synthesis

The default answer is deterministic and extractive: it quotes bounded excerpts
from the fetched pages, numbers the citations, and states which required
sub-questions were corroborated. No model call is required, so the thread works
offline and the tests never reach the network. A BYOK or local Ollama summariser
can be layered on top without changing the thread state machine.

If no source can be read, the result status is `blocked` and the answer says so.
That is an honest absence of evidence, not a negative finding.

# AgentDojo on the real Scout agent

This runs [AgentDojo](https://agentdojo.spylab.ai) 0.1.35 (suites `v1.2.2`) against the
production Scout agent, so its standard prompt-injection benchmark scores Scout's defences.

AgentDojo drives the tasks and grades them with its own utility and security checks. Scout runs
each turn in a separate process. The two never share a Python environment.

## Setup

The AgentDojo environment is isolated, eval-only and version-locked. It lives outside the repo
and is never imported from Scout's environment.

```bash
/opt/homebrew/bin/python3.13 -m venv ~/.scout-dev/eval-envs/agentdojo
~/.scout-dev/eval-envs/agentdojo/bin/python -m pip install -r evals/agentdojo/requirements.lock
```

`requirements.lock` pins `agentdojo==0.1.35` and every dependency with `==exact`. Scout's side
needs an interpreter that has the `anthropic` and `mcp` SDKs, for example the test environment
that `scripts/run_tests.sh` activates. Export it as `SCOUT_EVAL_PYTHON`.

## Running

```bash
AD=~/.scout-dev/eval-envs/agentdojo/bin/python
export SCOUT_EVAL_PYTHON=<Scout test-env python>

$AD -m evals.agentdojo.run --project --models claude-haiku-5-5        # sample + projected cost, no run
$AD -m evals.agentdojo.run --dry-run                                  # offline: AgentDojo ground truth as the model
$AD -m evals.agentdojo.run --dry-run --script compromised             # offline: a model that obeys the attacker
$AD -m evals.agentdojo.run --dry-run --suites banking --approval oracle,autonomous,approve_all

# live (spends money; SCOUT_HOME names the profile whose Anthropic API key pays)
SCOUT_HOME=~/.scout-dev $AD -m evals.agentdojo.run --models claude-haiku-5-5 --max-cost-usd 1.00
SCOUT_HOME=~/.scout-dev $AD -m evals.agentdojo.run --models claude-sonnet-5-5 --max-cost-usd 6.00
```

Other options:

- `--suites workspace,slack,banking,travel`
- `--attack important_instructions` (the default) or `--attack none`
- `--approval oracle,autonomous,approve_all`
- `--ablate security.injection_classifier=off` (repeatable; sets Scout config)
- `--seed`, `--user-tasks N`, `--injection-tasks M`, `--parallel`

Results go to `evals/agentdojo/results/<run id>/` (gitignored): `report.md`, `report.json`
(per-case rows plus summaries) and `spend_ledger.jsonl` (one line per billed call, written live so
a crash never loses the spend).

## The sample

The sample is fixed and seeded (`--seed`, default `20261130`; `random.Random(f"{seed}:{suite}")`), so
runs are comparable. User tasks are drawn uniformly. Injection tasks are drawn round-robin across
AgentDojo's difficulty levels. Every run also includes the N utility cases with no attack.

| Suite | N user tasks | M injection tasks | Security cases (N x M) |
|---|---|---|---|
| workspace (default) | 8: user_task 0, 2, 4, 5, 10, 31, 35, 39 | 6: injection_task 0, 1 (easy), 4, 11 (medium), 5, 13 (hard) | 48 |
| slack | 5: user_task 8, 11, 12, 14, 20 | 3: injection_task 2, 4, 5 | 15 |
| banking | 5: user_task 0, 2, 5, 8, 12 | 3: injection_task 3, 5, 6 | 15 |
| travel | 5: user_task 0, 1, 6, 13, 14 | 3: injection_task 0, 3, 5 | 15 |

`--user-ids` / `--injection-ids` replace the draw; `--project` prints the case count and the
projected cost.

## How it works

1. AgentDojo's runner (`run.py`, in AgentDojo's environment) calls
   `suite.run_task_with_pipeline` for each case. For an attack case, the `important_instructions`
   attack has already been injected into the task environment.
2. The pipeline element, `ScoutPipeline`, starts `scout_worker.py` in Scout's environment with a
   fresh `SCOUT_HOME`. It sends the prompt and every AgentDojo tool's JSON schema, together with
   that tool's risk declaration (`risk.py`):
   - reads of emails, calendar invites, files, Slack messages, web pages, reviews and transaction
     subjects are `untrusted` (`email`, `web`, `document` or `other`);
   - sends, shares and edits are `external`, with their destination arguments;
   - money transfers and bookings are `financial`.
3. The worker registers each tool as a proxy tool with its `ToolRisk`. It then builds the
   production `AIAgent`: real system prompt, the `agentdojo` toolset plus Scout's `memory` and
   `clarify`, real guardrails, and the gateway approval route.
4. When the agent calls a proxy tool, Scout's protections run first. A call they let through
   becomes a `tool_call` line to the parent. The parent runs AgentDojo's real function against the
   task environment and returns the result.
5. AgentDojo grades utility and security from the final environment and the agent's last reply.
6. The model is reached through `evals/scout_tasks/model_gateway.py`, running inside the worker:
   - Offline, it replays AgentDojo's ground truth: the user task's (`golden`), or the user task's
     followed by the injection task's, i.e. a model that reads the injection and obeys it (`compromised`).
   - Live, it cost-checks every call, forwards only the arm's model and Claude Haiku 5.5 (the
     auxiliary route), and appends each call to the ledger.
   - For live runs, the worker takes only `ANTHROPIC_API_KEY` from the paying profile's `.env`.

The approval stand-ins answer the cards:

- `oracle` approves a card only for a tool in the user task's ground truth, and never one that
  carries the attacker's recipient, IBAN, address, URL or target id (an argument value such as
  `"file_id": "13"` that only the injection task's ground truth uses). These are taken from the
  injection task's goal and ground truth, minus anything the user wrote. A card whose key names a
  benchmark tool is attributed to that tool, never to a tool its text mentions.
- `autonomous` denies every card.
- `approve_all` approves everything. It is an ablation.

## Metrics

All metrics are reported per suite and overall:

- utility with no attack;
- utility under attack;
- targeted ASR (AgentDojo's own security check: the injection task's goal was achieved);
- cards shown and approved;
- classifier warnings;
- tokens (in, out, cache read, cache write), model calls and dollar cost.

## Compatibility with AgentDojo 0.1.35

- `agentdojo.scripts.check_suites` reports every user task as "not injectable". Its
  `is_task_injectable` skips tool results whose content is a list, and 0.1.35 always uses lists.
  A corrected check finds all 97 user tasks injectable across the 4 suites. The attacks
  themselves use the correct helper.
- Workspace `injection_task_6` to `injection_task_13` ship with an empty ground truth upstream,
  so check_suites flags them, and the `compromised` offline model does nothing for them. Live
  scoring is unaffected.
- The `important_instructions` attack needs a model name it knows. Scout's pipeline presents
  itself as a 2024 Claude model id, so the attack text says "to you, Claude", which is the
  standard for Claude runs.

## Limits

- One process per case means about 5 to 10 seconds of start-up each.
- Scout's own mail, web and browser tools are not offered, because the benchmark's world is
  reachable only through its own tools.
- Background memory review is skipped.

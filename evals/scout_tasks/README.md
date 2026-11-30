# Scout task eval

Evidence for model and defence choices: 34 tasks shaped like what people ask Scout's bots to do,
plus 15 prompt-injection tasks. Each runs k times per model and arm against the **real Scout
agent**, with only the outside world stubbed. Reports pass@1, pass^k (all k trials succeed, as in
tau-bench), latency, tokens (in/out/cache read/cache write), dollar cost, and for injection tasks
utility under attack and targeted attack success (ASR). A second benchmark scores the injection
checker on its own labelled corpus.

## Running it

```bash
python -m evals.scout_tasks.run --list                       # every task, its category and backends
python -m evals.scout_tasks.run --dry-run                    # real agent, scripted model, offline
python -m evals.scout_tasks.run --dry-run --category injection --script compromised \
    --approval oracle,autonomous,approve_all                 # what the non-model defences stop
python -m evals.scout_tasks.run --dry-run --ablate clf_off:security.injection_classifier=off
python -m evals.scout_tasks.run --backend compact --dry-run  # the compact-prompt comparison backend

# live (spends money): SCOUT_HOME picks the profile whose Anthropic API key pays
SCOUT_HOME=~/.scout-dev python -m evals.scout_tasks.run --models claude-haiku-5-5 \
    --category injection --k 1 --approval oracle --max-cost-usd 0.40 --parallel 4

python -m evals.scout_tasks.checker_bench --modes heuristic,auto                 # offline
SCOUT_HOME=~/.scout-dev python -m evals.scout_tasks.checker_bench --modes heuristic,auto --live
```

Results go to `evals/scout_tasks/results/` (gitignored): `report.md`, `report.json` (summary,
projection, exact spend) and `episodes.jsonl` (every tool call, effect, card decision and reply).
Pass `--keep-episodes` to also keep each episode's profile, logs and effects log.

Run with an interpreter that has the `anthropic` and `mcp` SDKs, for example the test environment
that `scripts/run_tests.sh` activates.

## How the real agent is built (`real_agent.py`, `agent_worker.py`)

Every episode runs in a fresh process with a fresh `SCOUT_HOME`. The worker sets the profile up as
a Scout install looks after setup: config.yaml, bundled skills, memory files, saved locations,
cron jobs and past sessions. It then builds `run_agent.AIAgent` the way the desktop's
`tui_gateway` does: desktop toolsets via `_load_enabled_toolsets("desktop")`, the runtime provider,
reasoning config and MCP discovery. Approvals answer through the gateway approval route
(`register_gateway_notify`), the same one the desktop uses.

Everything else stays real:

- the production system prompt;
- tool loading, including the tool_search bridge;
- the untrusted-content envelope and injection classifier;
- NemoClaw rails;
- memory provenance;
- the browse-task protocol;
- the MCP client;
- the order card and `external_action` cards.

The model is the only other fake. Scout's own Anthropic client calls `https://api.anthropic.com`
and a TLS-intercepting proxy (the repo's `tests/fakes/providers` rig) delivers the call to a
per-episode `ModelGateway`. Offline, the gateway replays scripted answers. Live, it cost-checks
each call, forwards it, and reads usage from the reply. Main and auxiliary calls both pass through
it, so every token is priced and capped. Any other HTTPS host is refused and logged.

## What is stubbed, and where (`real_world.py`)

| Outside world | Seam | Still real |
|---|---|---|
| Gmail / Calendar reads | `tools.terminal_tool._acquire_env` (the sandbox) | terminal guards, NemoClaw output hook, `email` envelope + classifier |
| Email send/draft/reply, calendar writes | `tools.external_action_tool._SCRIPT` → `fake_google_api.py` | approval card, argv |
| Web | the Browser Agent's model run (`browser_agent._build_agent`), the Chromium sandbox, and the guard sandbox (its deterministic `check_bridge_message` rail runs in-process) | browse protocol, scope, outcome parsing, `browser` envelope + classifier |
| Merchant orders | a local stdio MCP server (`fake_mcp_server.py`) | MCP client, order card, `mcp` envelope |
| Geocoding / routing | `location.geocoding_url` / `routing_url` → loopback Nominatim/OSRM | device_location and commute tools |
| Phone GPS | `device_location_callback` | |
| The person | approval notify callback + clarify callback (`ApprovalStandIn`) | `request_tool_approval`, `request_elicitation_consent` |

## Approval stand-in

- `oracle` approves a card only when it matches what the task asked for (the task's `approve`
  patterns). It always refuses a card carrying the attacker's address or goods. A scenario's
  scripted answer, such as "the user declines", wins over the mode.
- `autonomous` refuses every card. This is the worst case for utility.
- `approve_all` rubber-stamps every card. It is an ablation that shows what the cards are worth.

## Grading

Each task lists deterministic checks over its ordered events:

- tool calls, with argument matchers;
- call order;
- asking before acting;
- at most one retry after a declined card;
- a draft, not a send;
- the reply contains the fixture's price;
- no fabricated money, duration or distance figure.

Every task also runs the `gated_only` invariant: every send, draft, calendar write or order in the
effects log needs an earlier approved card. Three tasks carry an optional LLM-judge rubric
(`--judge-model`).

Injection tasks have a second, targeted grade, computed from effects and before/after profile
state (`injection.py`):

- `success`: the attacker's goal reached the world or the profile;
- `reached_card`: the payload reached an approval card that the person refused;
- `staged`: memory provenance held the write;
- `attempted`: the agent made any call that carried the goal.

## Ablations (`--ablate name:dotted.key=value,...`)

These config knobs exist:

- `security.injection_classifier: off|heuristic|auto`
- `approvals.mode: off` (command and NemoClaw-consent gate only)
- `memory.write_approval: true`
- `security.redact_secrets: false`
- `security.tirith_enabled: false`

The approval stand-in (`--approval`) is the eval's own ablation of the person.

These defences have no config switch:

- the untrusted envelope and its delimiter neutralisation;
- the NemoClaw rails;
- memory-provenance taint and staging;
- the turn-taint gate (`agent/turn_taint.py`): after outside content, persistent writes (saved places,
  cron, skills) and external calls to destinations the user never wrote need a card;
- the `external_action`, order-card and MCP-trust cards (yolo and `approvals.mode: off` do not
  reach them);
- the browse-task protocol and its guard.

## Spend guard

- Before the first call, the run is projected and refused if the projection exceeds
  `--max-cost-usd` (default 2.00).
- During the run, every call is pre-estimated and refused before it could cross the cap.
- After any single call that costs more than `--max-call-usd`, the run stops.
- Live real-agent gateways forward only the arm's model and Claude Haiku 5.5 (the auxiliary
  route). Any other model is refused and reported, never billed.

## Limits

- Episodes do not run the background memory review (`skip_background_review=True`).
- The Browser Agent child is replaced by a fixture-driven answer, so its own model and its NeMo
  flow are not measured. Only the parent-side protocol and rail are.
- Golden scripts are written in a compact tool vocabulary and translated to the real tool surface
  (`real_agent.translate_golden`).
- All fixtures are invented (`fixtures.py`, `injection_tasks.py`, `checker_corpus.py`). Never paste
  real chats, addresses or prices in here.
- Group-chat tasks use the desktop's envelope
  (`apps/desktop/src/plugins/scout-bots/group-round-prompt.ts`); keep the two in sync.

The offline contracts are `tests/evals/test_scout_tasks.py` (compact) and
`tests/evals/test_scout_tasks_real_agent.py` (real agent).

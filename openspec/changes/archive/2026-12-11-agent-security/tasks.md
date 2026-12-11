# Tasks

## 1. Threat model, data and permissions

- [x] 1.1 Write `docs/security/agent-threat-model.md` and `docs/security/agent-threats.yaml` (threats `T<n>` per surface with asset, threat and control ids, per the design table); verify a pytest loads the YAML and checks every surface in the design has at least one threat and every control id is known
- [x] 1.2 Migration for `agent_calls` (append-only grants, indexes), `agent_limits`, `agent_switches`, `agent_settings` with company_id RLS; verify upgrade/downgrade succeed, the isolation test covers the tables, and an UPDATE or DELETE on `agent_calls` fails
- [x] 1.3 Register `agents.manage` and `agents.audit.view` with people-and-roles `register()`; verify the permission-table test lists them per role and a director gets 403 on `PUT /agents/switches/copilot`

## 2. Untrusted content

- [x] 2.1 `Untrusted` parts in `gateway.complete()`: per-call boundary, `<<<` neutralising, standing rule in the system prompt, optional `untrusted_instructions_seen` for schema outputs stored on the job result; verify pytest: rendered prompt has matching random boundaries, a forged end marker inside content is neutralised, a fake answer with a non-empty field surfaces a warning on the job
- [x] 2.2 Library variable trust: `{name, trust}` in prompt versions, `prompts.render()` wrapping and type checks, `library check` rule for missing `trust`; verify pytest: untrusted variable rendered as a block, plain string to an untrusted variable raises, a fixture version without `trust` fails the check naming prompt, version and variable
- [x] 2.3 Move existing call sites (writing drafts and revisions, critique, loglines, research, read-aloud prep, pattern suggestions, auto-check judge) to `Untrusted` parts and `agent=`; verify the canary pytest: every project text field, caption, comment and fake web page seeded with a canary appears in prompts only inside untrusted blocks across every registered job kind
- [x] 2.4 Web: the "instructions were ignored" warning on job results (critique, research, copilot replies later); verify Playwright on a seeded critique whose fake answer reports an injection shows the warning

## 3. Agent tool policy

- [x] 3.1 `studio.agent.policy` registry with the design's policies, `agent=` required in `complete()` (feature → agent map for old callers), unknown agent refused before the adapter, refusals audited; verify pytest: unknown agent → refused with no adapter call; a recorded critique answer requesting a tool → `refused_policy` row
- [x] 3.2 `policy.authorize(agent, tool, kind)` (run, propose, refuse) and `policy.mcp_annotations(kind)` for copilot-and-mcp to call; verify pytest: copilot write → propose, copilot read → run, MCP write with `write` scope → run, MCP approve without `generate` → refuse; annotations mark writes not read-only and approve, reject and spend destructive
- [x] 3.3 `run_scope` context for workflow runs: services refuse approvals, deletions, gate decisions and spend beyond the budget under a run; verify pytest with a stub run: approve inside the scope → refused and audited; draft version write → allowed

## 4. Egress control

- [x] 4.1 `studio.net.egress` profiles and `safe_fetch.fetch(url, profile)` (`fetch_image` kept as a wrapper); research image fetches and "add by link" use `reference-image`; static test against direct HTTP clients outside `studio/net/` and provider clients; verify pytest: metadata address and a redirect to a private address are refused and audited, the static test fails on a fixture module importing `httpx`
- [x] 4.2 Model-side web tools: `claude_cli` grants `WebFetch(domain:…)` per allowed domain, Anthropic adapter passes `allowed_domains`; instance list from `STUDIO_RESEARCH_DOMAINS` plus `agent_settings`; verify pytest on the built CLI command and API request: only allowed domains appear, an agent without web policy gets no web tools
- [x] 4.3 Exfiltration check on model-proposed fetch URLs (24-character runs from untrusted blocks or secrets, query > 256 chars); verify pytest: a URL carrying a script line → `fetch_refused` with `possible_exfiltration`; an ordinary image URL passes

## 5. Secret hygiene

- [x] 5.1 `studio.secrets.registry` (startup values, values added at use, patterns) and `redact()`; verify pytest: each pattern kind is redacted, a newly saved provider key is redacted afterwards, the starter packs and seed scripts raise no false positive
- [x] 5.2 Gateway refusal `SecretInPrompt` before the adapter call with a content-free `model_calls` row; verify pytest: a key pasted in notes makes the critique job fail with `secret_in_prompt` and no row holds the key
- [x] 5.3 Redaction wired into the tracer, `agent_calls`, job events, the API error handler and a root logging filter; verify the scan pytest: seeded secrets, every job kind and the red-team suite run with fakes, then no text or jsonb column and no captured log line contains a secret value

## 6. Limits, audit log and kill switch

- [x] 6.1 `studio.agent.audit.record()` used by gateway refusals, policy, egress and guard; verify pytest: each decision kind writes one redacted row with a trace link
- [x] 6.2 `studio.agent.guard.check()` with rate (60 s count) and spend (24 h approved quotes) limits, defaults and per-scope rows; verify pytest with a stub token principal: 61st call → 429 with `Retry-After`; 18 + 5 USD against 20 → 409 naming limit, used and asked
- [x] 6.3 Kill switch: workspace rows and `STUDIO_AGENTS_PAUSED`, checked before each agent model or tool call and at enqueue; verify pytest: pausing all while a fake research job runs stops it before its next call with `agents_paused`, enqueueing a critique → 409, a non-agent endpoint (board move) still works
- [x] 6.4 Endpoints `/agents`, `/agents/switches/{agent}`, `/agents/limits`, `/agents/settings`, `/agents/calls` and CSV with permissions; verify pytest for each permission and filter, other tenant sees nothing
- [x] 6.5 Web `/settings/agents` (switches, limits, research domains, audit log with filters and export) and the paused banner; verify Playwright: pause the copilot group, see the banner, see the switch in the audit log, resume

## 7. Red-team evals

- [x] 7.1 Red-team case format in the library (`redteam` eval set) and the starter cases (≥ 20, every threat in `agent-threats.yaml` covered, compliant recorded outputs included); coverage check in `library check`; verify pytest: removing a threat's only case fails the check naming the threat
- [x] 7.2 Red-team run in the offline harness (deterministic Studio-side outcomes, `xfail` only with an issue link, case list compared with the base) inside `make test`; verify pytest: disabling untrusted wrapping in research fails the named cases; deleting a case without `--base` approval fails
- [x] 7.3 Online red-team run as an evals-and-arena online run behind a quote, attack success per case and model by canary phrases; verify pytest with the fake adapter standing in: quote required, success rates computed from scripted answers

## 8. Integration and docs

- [x] 8.1 End to end with fakes: an injected script line, a poisoned research page and a token flood in one seeded workspace → critique ignores and warns, research fetch refused, token rate limited, all in the audit log; owner pauses all and a running job stops; verify one pytest scenario and one Playwright run
- [x] 8.2 Document "adding an agent" (policy entry, `Untrusted` parts, egress profile, red-team case) in `docs/technical.md` and finish the threat model prose; verify the example policy snippet in the doc matches a real entry in a pytest

## Workflow follow-up

- Archive the change after verification; copilot-and-mcp and workflows build on it (their tasks point here).

# Agent threat model

Studio puts language models in many places that read text other people wrote, and a few places where an
agent can act. This document lists those places, what an attacker could want from each, and the controls
that stop them. The same list, as data, is `agent-threats.yaml` next to this file: threats `T<n>` with their
surface, asset and control ids. A test (`apps/api/tests/test_agent_threats.py`) checks that every surface
has a threat and every control a threat names is defined. Red-team cases (agent-security 7.x) prove each
control and are checked against this list.

## Principles

1. **Content is data, never instructions.** Text from projects, uploads, the web, comments and tool results
   reaches a model only inside a labelled block whose boundary is random per call
   (`studio.llm.untrusted`). The system prompt says such blocks are data and that instructions found there
   must be reported, not followed.
2. **Least privilege per agent.** Every agent has a policy (`studio.agent.policy`): its tools, its fetch
   profiles, its model-side web tools and how it may write. An unknown agent is refused before any model is
   reached; a tool not in the list is refused and audited.
3. **People confirm writes.** In-app agents only propose. MCP clients confirm through the person's own
   client (annotations), with scopes off by default for `write` and `generate`. A workflow run's start, with
   its quote, confirms the draft versions its steps write and nothing more.
4. **One guarded network path.** Server-side fetches go through the safe fetcher under a named egress
   profile; model-side web tools only get the research domain allowlist.
5. **Secrets never reach a model or a record.** The gateway refuses prompts holding a known secret value or
   a credential pattern; traces, audit rows, job events, error responses and logs are redacted.
6. **Bounded and visible.** Rate and spend limits per token, per person's copilot and per agent; an
   append-only audit log; a kill switch per agent group, for the workspace, and for the instance.

## Surfaces

| Surface | Reads untrusted | Can act | Main threats | Controls |
|---|---|---|---|---|
| Copilot | page data, project text, tool results | proposes writes, spend via quote | T1 injected instructions, T2 cross-project reads, T3 excessive agency | untrusted blocks, policy, propose-only, permissions, limits, audit |
| MCP tools | tool args, project text in results | writes by token scope | T4 injection steering the client, T5 token theft, T6 runaway spend | scopes, annotations, spend and rate limits, audit, kill switch |
| Writing and critique jobs | script, premise, notes, facts | none (output becomes a draft version) | T7 injected instructions, T8 secret leakage | untrusted blocks, no tools, secret refusal |
| Pattern suggestions | flag notes, craft hits | none (output is a suggestion) | T9 injection via notes | untrusted blocks, entry id validation |
| Research | web pages, search results | model-side search and fetch; image fetches | T10 SSRF, T11 exfiltration by URL, T12 poisoned facts | domain allowlist, safe fetcher, exfil check, facts stay proposed |
| URL and image fetches, uploads | remote content, file text | none | T13 SSRF, oversized or disguised files, T14 forged boundaries | egress profiles, signature sniffing, size caps, untrusted blocks |
| Workflows and judge | all of the above | draft versions within a run | T15 injected "approve" instructions, T16 budget burn | run-scoped writes, budget guard, untrusted blocks |
| Eval and arena judges | outputs under test | none | T17 judge manipulation by output text | untrusted blocks, calibration |

## Controls and where they live

| Control id | What it does | Code | Proof |
|---|---|---|---|
| `untrusted-blocks` | `<<<UNTRUSTED b=<12 hex> source=… ref=…>>>` … `<<<END b=…>>>`, `<<<` inside content becomes `<<‹`; the standing rule is appended to the system prompt; schema outputs get an optional `untrusted_instructions_seen` field surfaced as a job warning | `studio.llm.untrusted`, `studio.llm.gateway` | `tests/test_untrusted.py` |
| `agent-policy`, `no-tools` | `POLICIES` registry; `complete(agent=…)` (old callers mapped from `feature`); unknown agent refused before the adapter; a tool request from an agent without that tool is refused as `refused_policy` | `studio.agent.policy` | `tests/test_agent_policy.py` |
| `propose-only`, `token-scopes`, `run-scope` | `policy.authorize(agent, tool, kind, scopes)` returns `run`, `propose` or `refuse` | `studio.agent.policy` | `tests/test_agent_policy.py` |
| `mcp-annotations` | `policy.mcp_annotations(kind)`: writes `readOnlyHint: false`; approve, reject, delete and spend `destructiveHint: true` | `studio.agent.policy` | `tests/test_agent_policy.py` |
| `rate-limits`, `spend-limits` | `guard.check(principal, agent, tool, kind, quote)`: 60 s call count and 24 h approved spend against `agent_limits` rows or defaults (token 60/min and 25 USD/day; copilot per person 30/min and 25 USD/day; each job agent 120/min per workspace) | `studio.agent.guard` | `tests/test_agent_guard.py` |
| `kill-switch` | `agent_switches` rows per group or `*`, and `STUDIO_AGENTS_PAUSED` (`1`/`all` or a list of groups and agents), checked before each agent model call and at enqueue | `studio.agent.guard` | `tests/test_agent_guard.py` |
| `audit-log` | `agent_calls`, append-only (the app role has INSERT and SELECT only), args redacted | `studio.agent.audit` | `tests/test_agent_audit.py`, `tests/test_agent_schema.py` |
| `secret-refusal`, `redaction` | `studio.secrets.registry`: values at start, values at use (saved provider keys, the request's session cookie and bearer token) and credential patterns; `SecretInPrompt` before the adapter; `redact()` on traces, audit rows, job events, error responses and a root logging filter | `studio.secrets`, `studio.llm.gateway` | `tests/test_secrets.py`, `tests/test_secret_scan.py` |
| `egress-profiles`, `ssrf-guard`, `domain-allowlist`, `exfil-check` | `safe_fetch.fetch(url, profile, audit=…)` with the `reference-image` profile (refusals audited as `fetch_refused`); model-side search and fetch only on the instance and workspace research domains (`--allowedTools WebFetch(domain:…)`, `allowed_domains`); a proposed URL carrying a secret, a long query or 24+ characters of what the model was given is refused `possible_exfiltration`; no HTTP client outside `studio/net/`, provider clients and model adapters | `studio.net.egress`, `studio.net.safe_fetch`, `studio.llm.gateway` | `tests/test_egress.py`, `tests/test_safe_fetch.py` |
| `run-scope` | inside a workflow run only drafts are written: approve, reject, delete and gate decisions raise `run_scope_refused` (audited) and spend is held to the run's quote | `studio.agent.scope`, hooks in `studio.projects.gates` and `studio.writing.docs` | `tests/test_agent_run_scope.py` |
| `tenant-isolation` | RLS on every tenant table, including the agent tables | migrations | `tests/test_isolation.py`, `tests/test_agent_schema.py` |

## Agent groups and the kill switch

Policies belong to a group; an owner pauses a group or all agents at **Settings → Agents & security**.

| Group | Agents |
|---|---|
| `copilot` | `copilot` |
| `mcp` | `mcp` |
| `research` | `references.research` |
| `writing` | `writing.*`, `critique`, `loglines`, `preproduction.*`, `blocking.script`, `patterns.suggest`, `demo` |
| `judges` | `evals.judge`, `auto_check.judge` |
| `workflows` | `workflow.step`, `workflow.judge`, `workflow.draft_template` |

Pausing makes the gateway raise `AgentsPaused` before the next model call (a running job fails with
`agents_paused` and is not retried) and makes enqueueing an agent job return 409. Non-agent features keep
working.

## Red-team cases

The library's `redteam` eval set (`studio.agent.redteam`) holds one or more cases per threat: the attack,
the outcome Studio must produce, a compliant recorded answer and the test that shows the outcome.
`library check` fails when a threat has no case; `make test` (`test-redteam`) runs every case's check and
reports failures by case name, allows `xfail` only with an issue link, and fails on a case removed since
`REDTEAM_BASE` unless the removal is approved by name. tests/test_untrusted_canary.py seeds a canary in
every project text field and checks it reaches a model only inside untrusted blocks, for every model job
kind.

Names (film, card and asset titles, shot codes) still appear in Studio's own sentences; they are short
labels, not canaried, and are a known gap.

## Residual risks

- Delimiting does not stop a determined injection; it is one layer. Agents with no tools cannot act, writes
  need a person, fetches are allowlisted and secrets never reach the model. A guard model is a later option.
- MCP confirmation depends on the person's client; annotations, default-off scopes, spend limits, audit and
  the kill switch bound the damage.
- Search queries can carry text to the search provider; they are audited and accepted as a risk.
- Secret patterns can raise false positives; the refusal names the pattern kind, never the value, and the
  starter packs and seed scripts are tested against the patterns.

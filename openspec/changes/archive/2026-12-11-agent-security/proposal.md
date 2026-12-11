# Proposal

## Why

Studio puts language models in many places that read text other people wrote: the critique and writing jobs
read scripts and notes that collaborators, guests and clients can edit; research reads web pages; uploads and
reference links bring in outside files; and the copilot, MCP tools and workflows can act. Today the only
defence written down is one line in copilot-and-mcp ("the copilot can only propose writes"). Before the
copilot and MCP server ship, every agent path needs the same controls: a threat model, untrusted content kept
apart from instructions, least-privilege tools, guarded network egress, secrets kept out of prompts and
traces, limits, an audit trail, a kill switch, and a red-team suite that blocks a merge when a defence
regresses.

## What Changes

- **Threat model**: `docs/security/agent-threat-model.md`, one row per place an LLM or agent acts (copilot,
  MCP tools, critique and writing jobs, prompt-pattern suggestions, research with web search and fetch, URL and
  image fetches, uploads, workflows and their judge, eval and arena judges): assets, threats, controls and
  the test that proves each control.
- **Untrusted content**: text from projects, uploads, the web and tool results reaches a model only inside
  delimited, labelled blocks with a per-call random boundary, under a standing instruction that such blocks
  are data; library prompts declare which variables are untrusted and the resolver wraps them.
- **Agent tool policy**: each agent has its own tool allowlist and fetch profile; agents can only propose
  writes, and a person confirms each one (for MCP, the person's own client confirms each annotated write;
  spending still needs `approve_quote`); a workflow run's start, with its quote and budget, confirms the draft
  versions its steps write.
- **Egress control**: every server-side fetch goes through preproduction's safe fetcher with a named egress
  profile (allowed hosts, schemes, types, sizes); model-side web tools run only with a domain allowlist.
- **Secret hygiene**: secrets never enter prompts or traces: the gateway refuses a call whose prompt holds a
  known secret value or credential pattern, and traces, agent audit rows, job events and logs are redacted by
  value and by pattern.
- **Limits, audit log and kill switch**: per-token and per-agent rate and daily spend limits; an append-only
  audit log of every agent action, proposal, confirmation, refusal and fetch; an owner kill switch per agent
  or for all agents (instance-wide by environment variable).
- **Red-team evals**: a suite of prompt-injection and data-exfiltration cases run by the offline eval harness
  in `make test` (CI later), failing on any regression; online runs against real models behind a quote.
- Cross-references: copilot-and-mcp and workflows build on these controls; their tasks point here.

Use cases delivered: C2, C3, C4 (safety side), W3, W4 (agent limits), R1, R2 (safe research and fetches),
D4 (critique reads untrusted script text safely), S5 (no cross-tenant leaks through agents). New use cases to
add to `docs/product-overview.md` (proposed IDs C7–C9): pause all agents, see what agents did, limit a token.

Out of scope: OAuth for MCP; a content classifier or second model screening every input (kept as a later
option); sandboxed code execution (no agent runs code); antivirus scanning of uploads; DLP on generated media;
the general security review, dependency audit and `SECURITY.md` (open-source-release).

## Capabilities

### New Capabilities
- `untrusted-content`: how outside and user-authored content is labelled, delimited and declared before it
  reaches a model.
- `agent-tool-policy`: per-agent tool allowlists, propose-only writes and the person's confirmation.
- `egress-control`: the fetch allowlist profiles, SSRF guards and limits on model-side web tools.
- `secret-hygiene`: keeping secrets out of prompts, traces, audit rows, events and logs.
- `agent-guardrails`: per-token and per-agent rate and spend limits, the audit log of agent actions and the
  kill switch.
- `red-team-evals`: the prompt-injection and exfiltration case suite and its merge-blocking regression rule.

### Modified Capabilities
(none)

## Impact

- API: package `studio.agent` (policy registry, guard, audit), `studio.llm` (untrusted blocks, secret
  refusal), `studio.net` (egress profiles over `safe_fetch`), `studio.secrets` (registry and redactor); one
  migration (`agent_calls`, `agent_limits`, `agent_switches`); `studio.traces` redaction extended.
- Library: prompt variables gain an `untrusted` flag; red-team cases as an eval set with recordings.
- Web: Settings → Agents & security (`/settings/agents`): kill switches, limits, audit log.
- Docs: `docs/security/agent-threat-model.md`.
- Depends on: learning-loop (tracer, library, prompts), evals-and-arena (offline harness, online runs),
  preproduction-and-references (safe fetcher, research), development-stages (critique and writing jobs),
  people-and-roles (permissions, usage). Required by: copilot-and-mcp, workflows.

# Proposal

## Why

Studio now covers the whole road from idea to reviewed takes, and learns from rejections, but every step
still needs the maker to know which page and which button comes next. A copilot that knows the page and the
project, and a Claude connection over MCP, let people run a project by talking to it, provided neither can
ever do more than the person, spend without a quote and a yes, or act without leaving a trace.

## What Changes

- **Copilot panel** on every page of the app: knows the current page and project, answers "what is next?"
  and other questions from the same reads the pages use, and names the craft-pack entries behind any craft
  advice with links to them.
- **Act with confirmation**: the copilot proposes actions (the exact operation and its inputs, in plain
  words); nothing changes until the person confirms; anything that spends shows its quote and confirming is
  the yes. A refused action (permission, gate, cap) is shown with its reason.
- **Agent tools from the public API**: one catalogue of tools, each bound to a public API operation and
  marked read, write or spend; the copilot and the MCP server both use it, so there are no private
  endpoints. Every agent action is recorded with who, via what, the operation, inputs and result, and shows
  in the activity log and run traces.
- **MCP server** at `/api/mcp` (Streamable HTTP) with tools for projects, script, shots, generation, review
  and, as later changes tag their operations, export and workflows.
- **API tokens**: named personal tokens with scopes and an optional single project, shown once, stored
  hashed, revocable at once; a token can never do more than its owner's current role. Settings → Connect
  Claude gives a one-snippet setup and a connection test.

Use cases delivered: C1, C2, C3, C4, C5, C6 (plan items COP-1 to COP-5, COP-7).

Out of scope: building workflows with the copilot (workflows change, which calls its own draft endpoint
through this catalogue); undoing copilot actions as a separate feature (versions are append-only, so earlier
versions stay available); voice input; OAuth for MCP clients (bearer tokens only for now); token rate limits
(open-source-release hardening); the copilot acting on a guest's behalf.

## Capabilities

### New Capabilities
- `copilot`: the page-aware in-app assistant, its read-only answers, confirm-before-act actions, quotes for
  spending, refusal explanations, citations of craft-pack entries, and the record of every action it takes.
- `mcp-server`: the MCP endpoint, its tool catalogue drawn from public API operations, quote-and-yes for
  spending tools, and per-call attribution.
- `api-tokens`: personal access tokens with scopes, optional project binding, revocation, the
  effective-permission rule, and the connect-Claude snippet and connection test.

### Modified Capabilities
(none)

## Impact

- API: `studio.agent` (tool catalogue built from OpenAPI operations tagged `x-agent-tool`, in-process
  dispatcher that replays a call through the app as the caller, action log), `studio.copilot` (threads,
  messages, proposals, `copilot.reply` job), `studio.mcp` (MCP server mounted at `/api/mcp`),
  `studio.tokens` (tokens, bearer authentication producing a `Principal` with `via=token`); one migration.
- Existing routes: operations for projects, script, shots, keyframes, takes, quotes and review get
  `x-agent-tool` tags; no behaviour change.
- Web: Copilot panel in the app shell, action cards, citation links; Settings → Connect Claude (tokens,
  snippet, connection test).
- Dependencies: the `mcp` Python SDK.
- Depends on: people-and-roles (`Principal`, permission registry), projects-and-board (desk "what is next",
  `activity.record`), generation-core (cost-quotes approval), review-and-approval (gate refusals),
  learning-loop (run traces, craft index).

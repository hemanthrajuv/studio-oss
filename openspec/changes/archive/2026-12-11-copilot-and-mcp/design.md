# Design

## Context

Every Studio action is already a public API operation guarded by `require(permission)` with a `Principal`
(people-and-roles), refused by review gates with a 409 body (review-and-approval), quoted and approved
through cost-quotes (generation-core), logged by `activity.record()` (projects-and-board) and traced
(learning-loop). The project desk (projects-and-board) computes "what is next". The craft index
(learning-loop) is searchable at `/api/packs/search`. See proposal.md for why; specs/ define behaviour.

## Goals / Non-Goals

**Goals:** one tool catalogue for both agents, derived from the public API so a private path cannot exist;
agent calls that pass through exactly the middleware and permission checks a browser call does; a token
model that can only narrow a person's rights.

**Non-Goals:** autonomous multi-step runs (workflows change); OAuth for MCP; streaming tool results; the
copilot acting for guests; per-token rate limits (open-source-release).

## Decisions

### Tool catalogue from tagged OpenAPI operations
Routes opt in with `openapi_extra={"x-agent-tool": {"name": "approve_output", "kind": "read|write|spend|
quote_approval", "summary": "Approve {kind} {id}"}}`. `studio.agent.catalogue` reads the app's own OpenAPI
document at start and builds tools: input schema = path + query params + request body schema, output = the
2xx response schema, plus method, path and kind. Tagged in this change: projects (list, get, create), desk
(status and next), script (get, start draft, revise, approve), shots (list, get, update), keyframes (quote,
generate, list), takes (animate quote, animate), quotes (get, approve), review (get, verdict, comments,
queue), traces (get), packs (search, get entry). Later changes tag their own operations (export,
workflows) and the tools appear with no change here. Never tagged: `/auth/*`, `/tokens/*`, `/copilot/*`,
`/members/*`, `/shares/*`, `/packs/reload`. *Alternative:* hand-written tool functions calling services.
Rejected: they would drift from the API and become the private endpoints the principles forbid.

### In-process dispatcher
`agent.dispatch(caller, tool, args)` builds the HTTP request from the tool and runs it through the same
FastAPI app with `httpx.AsyncClient(transport=ASGITransport(app))`, so routing, validation, CSRF/Origin,
`require()`, gates, caps and RLS all run unchanged. Caller credentials: for the copilot, the person's session
cookie, CSRF token and app Origin taken from the already-verified confirm or message request; for MCP, the
bearer token. The dispatcher adds `X-Studio-Agent: <via>;ref=<id>;sig=<hmac>` signed with
`STUDIO_SECRET_KEY`; a middleware verifies it and sets `principal.agent = copilot|mcp` (unsigned or forged
headers are ignored). `activity.record()` appends "via copilot" or "via MCP (<token name>)" when
`principal.agent` is set. Each dispatch writes an `agent_calls` row and a `step` span on the current trace.
Responses passed to the model are truncated to 16 KB with a note.

### API tokens
Table `api_tokens` (tenant): id, company_id, user_id, name, prefix (first 8 chars, shown), token_hash
(sha256), scopes text[], project_id null, created_at, last_used_at, expires_at null, revoked_at, revoked_by.
Token format `stu_` + 32 random bytes (base62). Bearer middleware: only `Authorization: Bearer`, resolved
through a `SECURITY DEFINER` function `api_token_lookup(hash)` (company unknown before lookup) that returns
the row only when not revoked or expired; it builds `Principal(via=token, token_id, scopes, project_id)`,
skips CSRF (no cookie is read for that request) and rejects requests that carry both a session cookie and a
bearer token with 400. `last_used_at` is updated at most once a minute. Removing a member revokes their
tokens (subscriber on the membership removal of people-and-roles).
Scopes narrow permissions through `studio.tokens.scopes.SCOPE_OF: dict[permission, scope]`: `read`
(`*.view`, `learning.view`, `traces.view`), `write` (`content.edit`, `projects.create`, `projects.edit`,
`tasks.*`, `comments.create`), `generate` (`generation.run`), `review` (`review.verdict`, `content.approve`,
`gates.approve`). `require()` for a token principal checks the role as usual, then that the permission's
scope is in the token's scopes; unmapped permissions are denied to tokens. A test walks the permission
registry and fails if any permission is neither mapped nor listed as token-denied. A project-bound token
answers 404 for other projects (same as non-membership).

### Copilot conversation and reply loop
Tables (tenant): `copilot_threads` (id, project_id null, user_id, created_at), `copilot_messages`
(id, thread_id, role, text, page jsonb, citations jsonb, job_id, created_at), `copilot_actions` (id,
thread_id, message_id, user_id, tool, args jsonb, summary, kind, quote_id, status `proposed|done|refused|
dismissed|expired|needs_reconfirm`, result_status, result jsonb, confirmed_at, expires_at), `agent_calls`
(id, user_id, via, token_id, action_id, tool, args jsonb (redacted), status_code, duration_ms, trace_id, at).
Threads are readable only by their author (checked in code on top of company RLS).
`POST /copilot/threads/{id}/messages {text, page}` stores the message and enqueues `copilot.reply` (llm
pool); the panel streams it through the job SSE route. The job:
1. Page context: `page` is `{route, project_id, subject_refs}` sent by the web app; a per-route map lists
   which read tools to prefetch (board → desk next; take page → review summary and trace; library → prompt).
2. Loop (max 4 steps, max 6 read calls per step): gateway call with feature `copilot`, the house voice
   (plain words, short), the context, and the catalogue split into read tools (callable) and write/spend
   tools (proposable), with JSON schema output `{say, read_calls[], proposals[], citations[]}`. Read calls
   run through the dispatcher as the person; results feed the next step.
3. Proposals become `copilot_actions` with a plain summary rendered from the tool's summary template; for
   `spend` tools the job calls the tool's quote operation (creating a quote spends nothing) and stores
   `quote_id`. Citations are entry ids validated against `pack_entries`; unknown ids are dropped.
The model is the company's configured assistant model from model-settings, else `STUDIO_COPILOT_MODEL`; the
panel shows its name. *Alternative:* native tool-use streaming per adapter. Rejected for now: the gateway's
schema output works identically for the CLI, API and fake adapters, which keeps tests deterministic.

### Confirm
`POST /copilot/actions/{id}/confirm` (session, CSRF-checked, author only, status `proposed`, not past
`expires_at` = 10 minutes): for spend actions it re-reads the quote; if expired or changed it returns
`needs_reconfirm` with the new quote; otherwise it dispatches the quote approval operation and then the run
operation. Non-2xx results (403, 409 gate, 422 cap) mark the action `refused` with the API error body, which
the card shows verbatim. Dismiss sets `dismissed`.

### MCP server
The `mcp` Python SDK's Streamable HTTP server (stateless mode) is mounted at `/api/mcp`, so it shares the
app's origin and the Next.js `/api/*` rewrite. Authentication is the bearer middleware; tools are registered
from the catalogue at start with annotations: read → `readOnlyHint`, write → `destructiveHint=false`,
spend and quote approval → `destructiveHint=true`, so MCP clients ask the person before calling them. A spend
tool returns the quote (id, price, GPU time) and never runs work; only `approve_quote` followed by the run
tool starts it, and `approve_quote` needs the `generate` scope. Tool errors carry the API status and body.
*Alternative:* a separate MCP process calling the API over HTTP. Rejected: one more service to run; the
in-process dispatcher already gives the same guarantees.

### Endpoints (under `/api`) and permissions
Registered: `copilot.use` (all roles but client), `tokens.manage` (all roles but client, own tokens),
`tokens.admin` (owner: list and revoke any token), `agent.calls.view_all` (owner).
| Method, path | Permission |
|---|---|
| POST `/copilot/threads`; GET `/copilot/threads/{id}`; POST `/copilot/threads/{id}/messages` | `copilot.use` (session only) |
| POST `/copilot/actions/{id}/confirm`; POST `/copilot/actions/{id}/dismiss` | `copilot.use`, author only |
| GET `/agent/tools` | signed in or token |
| GET `/agent/calls?via&token_id` | own calls; all with `agent.calls.view_all` |
| GET, POST `/tokens`; POST `/tokens/{id}/revoke` | `tokens.manage` (own); `tokens.admin` (any) |
| GET `/tokens/whoami` | bearer token only (owner, workspace, scopes, project, tool count) |
| `/mcp` (Streamable HTTP) | bearer token only |

### Screens
- Copilot panel (app shell right drawer, layout from studio-design screen 16): close, context line
  ("Looking at: page · project · model"), message log, action cards (summary, inputs, quote block with price
  and GPU time for spend, Confirm / Dismiss, result or refusal reason), citation links to
  `/packs/[pack]/[entry]`, suggestion chips per page ("What's next?", "Why was this rejected?", "Which model
  for a close-up?"), input. The Copilot button is in the top bar for every role but client.
- Settings → Connect Claude (`/settings/connect`): tokens table (name, scopes, project, prefix, created, last
  used, Revoke), "New token" dialog (name, scope checkboxes, optional project, optional expiry), one-time
  reveal with the Claude Code command (`claude mcp add --transport http studio <origin>/api/mcp --header
  "Authorization: Bearer <token>"`) and a Claude Desktop JSON block, and "Test connection" showing the last
  `whoami` or tool call from that token, or "no call yet" with a checklist. Workspace owners in team mode also
  see all members' tokens.

## Risks / Trade-offs

- [Prompt injection in project text tells the copilot to act] → the copilot can only propose writes; every
  change needs the person's click; read calls cannot change data.
- [MCP client auto-approves spending] → approval is its own tool, annotated destructive, needs the
  `generate` scope; owners can issue tokens without it; quotes still respect project caps.
- [Dispatcher drifts from real browser behaviour] → it runs the real ASGI app; a test calls the same
  operation directly and via the dispatcher as each role and compares status codes.
- [Token leaked] → hashed at rest, shown once, prefix for identification, optional expiry and project
  binding, instant revoke, owner can revoke any.
- [Catalogue misses a needed operation] → a test asserts the required tool set (project, script, shots,
  generate, review) exists and every tool maps to an operation in the public OpenAPI document.
- [Large API responses blow the model context] → 16 KB truncation with a note telling the model to narrow
  the read.

## Migration Plan

Additive migration and route tags; no behaviour change for existing callers. Rollback drops the new tables,
unmounts `/api/mcp` and removes the bearer middleware; route tags are inert without the catalogue.

## Implementation notes

Recorded by st-cm1 while implementing groups 1-4, 6.1, the API side of 8.1, and 8.2.

- **Migration id.** The migration is `0012_1_copilot_and_mcp`, chained on the head that was current then
  (`0014_1`). It adds `api_tokens`, `copilot_threads`, `copilot_messages` and `copilot_actions` with row-level
  security, and the SECURITY DEFINER function `api_token_lookup(hash)`. A bearer token is resolved before any
  workspace is known, so the lookup runs through that function, which returns live tokens only. The hash is then
  compared in constant time.
- **`copilot_actions.quote` (jsonb).** This column was added to the design's table. It stores a snapshot of the
  quote (total, GPU time, items, expiry) for the card, and confirm compares the snapshot with the live quote.
- **Where the code lives.** The design names `studio/agent/catalogue.py` and `studio/agent/dispatch.py`. Both are
  new files in agent-security's folder, together with `studio/agent/tool_routes.py`; no existing agent-security
  file was edited. Tokens live in `studio/tokens/`, the copilot in `studio/copilot/` and the MCP server in
  `studio/mcp/`, and `studio/copilot/setup.py` wires them up with one hunk in `main.py`. The other hunks are:
  `deps.py`, where the bearer branch of `current_auth`, the scope check in `require` and the 404 for
  project-bound tokens live; `projects/activity.py`, which adds the "via copilot" and "via MCP (<name>)" labels;
  and the `x-agent-tool` tags.
- **Audit row for copilot actions.** `agent_calls.proposal_id` holds the copilot action id, since agent-security's
  table has no `action_id`. Token REST calls made directly (without MCP) are audited as agent `mcp`, with the tool
  name `"<METHOD> <path>"`, after `guard.check`.
- **Copilot sessions.** Copilot dispatches, both reads in the reply job and confirms, run under a short-lived
  session made for that one dispatch and revoked after it, not the request's own cookie. The dispatched call is
  signed in the `X-Studio-Agent` header with an HMAC, an expiry and the user's id. The app ignores the header
  unless it verifies and matches the caller.
- **Copilot model.** It is set with `STUDIO_COPILOT_MODEL` (default `claude-sonnet-5-5`), because model settings
  have no copilot step.
- **Tool kinds.** The quote-making tools (`generate_keyframes`, `generate_final_keyframe`, `animate_shot`) are kind
  `write` with `quote: true`. Only `approve_quote` is kind `spend`. A copilot proposal for a quote tool makes the
  quote straight away and becomes an `approve_quote` card that shows the price.
- **Confirming a spend.** Confirm compares the card's price with a fresh read of the quote. Then generation-core's
  accept decides expiry and price: a refusal that carries `new_quote_id` or `replaced_by` turns the card into
  `needs_reconfirm` on the fresh quote.
- **MCP transport.** Each request gets its own stateless `StreamableHTTPSessionManager` with JSON responses.
  DNS-rebinding protection is off because the endpoint accepts only a bearer token: a cookie together with a
  token is refused with 400, and a request without a bearer is refused with 401.
- **Default deny for tokens.** A token request to a route that names no permission is refused. The exceptions
  are a read-tagged agent tool, which needs the `read` scope, and a route marked `token_open`. A test walks the
  permission registry and fails on any permission that is in neither `SCOPE_OF` nor `TOKEN_DENIED`.
- **`review_reasons` tool.** `GET /review/reasons` is tagged as a read tool, so an MCP client can find a valid
  reason before rejecting.
- **Known gaps, outside these paths.**
  - Free quotes still auto-run. generation-core's `quotes.create` runs a free quote (0 USD, no warnings) at once,
    also when the copilot or a token asked for it. The fix is a one-line hunk there
    (`and not agent_asked(auth)`), which was blocked for this session. `tests/test_copilot.py` keeps a strict
    xfail for it.
- **Two gaps found later and now closed (commit 59c4124).**
  - `allows()` now checks the token's scopes as well as the role. A per-request grants holder
    (`people.permissions.REQUEST_GRANTS`) is opened by `GrantsMiddleware` and filled by bearer authentication;
    unmapped and denied permissions are refused. Every direct `allows()` call therefore narrows a token with no
    change to its caller. Inside `require()`, `holds()` checks the role and then names the missing scope.
  - A project-bound token now sees only its own project. `GET /projects` lists that project alone, and creating
    a project is refused. Trace visibility is limited to the bound project. Routes that are not agent tools and
    not under `/projects/{project_id}` are closed to such a token (403 `project_bound`).

Web (session lsweb, 5.1, 5.2, 6.2, 7.1):
- The drawer keeps one thread per project for the browser tab (sessionStorage), and its open state across pages.
  The page it sends is the path with ids as placeholders (`/p/[project]/shots/[id]`), the project, and the ids
  it can read from the path (shot, take, keyframe, trace). The reply streams over the job's SSE through
  `useJob`, which was pulled out of JobProgress so both share it. When it finishes, the thread is re-read for
  the answer, its citations and its cards.
- Markdown links in an answer become in-app links only when the href parses to this origin; anything else, external
  sites included, keeps only its label, since model output may carry injected links.
- After a card is confirmed, the drawer dispatches a window `focus` event. Pages that reload on focus (the
  board, the desk) show the change at once, without a copilot-specific hook in their code.
- The Copilot button shows only when `copilot.use` holds for the page's project, so a client never sees it.
- 6.2 is a Playwright API test through the web origin's `/api` rewrite. MCP answers JSON, and initialize,
  `tools/list`, no-token 401 and revoked-token 401 are all checked.
- Settings → Connect Claude: "Test connection" lists the token's last call from `GET /agent/calls?token_id=`.
  The value is shown only in the reveal dialog and is never kept in page state after it closes.

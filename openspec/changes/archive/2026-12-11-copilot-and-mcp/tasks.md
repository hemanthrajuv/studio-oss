# Tasks

Security controls come from agent-security (built first): untrusted blocks (2.x), agent policy (3.x), egress (4.x), secret redaction (5.x), limits, audit log and kill switch (6.x), red-team cases (7.x).

## 1. Data and permissions

- [x] 1.1 Migration for `api_tokens`, `copilot_threads`, `copilot_messages`, `copilot_actions`, `agent_calls` with company_id RLS, and the `api_token_lookup(hash)` SECURITY DEFINER function (`agent_calls` already exists from agent-security 1.2: do not create it here); verify upgrade/downgrade succeed and the isolation test covers the new tables
- [x] 1.2 Register `copilot.use`, `tokens.manage`, `tokens.admin`, `agent.calls.view_all` with people-and-roles `register()`; verify the permission-table test lists them per role and a client gets 403 on `/copilot/threads`

## 2. API tokens

- [x] 2.1 Token create (shown once, `stu_` format, hash stored, prefix), list (own; all with `tokens.admin`), revoke, optional expiry and project binding; revoke on member removal; verify pytest: value never returned twice, revoked → 401 next call, owner revokes another member's token, removed member's tokens stop
- [x] 2.2 Bearer middleware producing `Principal(via=token)` (then agent-security 6.2 `guard.check` for token rate and spend limits): Authorization header only, no CSRF for bearer requests, cookie + bearer → 400, query-string token ignored, `last_used_at` throttled; verify pytest for each case
- [x] 2.3 Scope map with default deny wired into `require()`, project binding as 404; verify pytest: read-only token write → 403 naming the scope, demoted owner loses rights on next request, project-bound token → 404 on another project, registry walk fails on an unmapped permission
- [x] 2.4 `GET /tokens/whoami` (owner, workspace, scopes, project, tool count); verify pytest with a valid and a revoked token

## 3. Agent tools and dispatcher

- [x] 3.1 `x-agent-tool` tags on the operations listed in design and the catalogue builder from the app's OpenAPI; `GET /agent/tools`; verify pytest: every tool maps to an operation in `/api/openapi.json`, the required set (projects, desk, script, shots, keyframes, takes, quotes, review) exists, excluded paths (`/auth`, `/tokens`, `/copilot`, `/members`, `/shares`) never appear
- [x] 3.2 Dispatcher (calls agent-security 3.2 `policy.authorize`, 6.2 `guard.check` and 6.1 `audit.record`; `agent_calls` rows are written through 6.1) through the ASGI app with session or bearer credentials and the signed `X-Studio-Agent` header; `principal.agent`; `agent_calls` rows; `step` spans; activity entries labelled "via copilot" / "via MCP (<name>)"; 16 KB truncation; verify pytest: for each role, direct call and dispatched call return the same status for approve, animate (gate 409 body identical) and generate (cap 422); forged agent header is ignored; activity label present
- [x] 3.3 Document the tagging convention for later changes in `docs/technical.md` (how to make an operation an agent tool, kinds, never-tag list); verify the example snippet in the doc matches a real tagged route

## 4. Copilot backend

- [x] 4.1 Threads and messages endpoints (author-only reads) and `copilot.reply` job (page data and tool results as agent-security 2.1 `Untrusted` parts, `agent=copilot`): page-context prefetch map, read loop (≤4 steps, ≤6 reads per step) through the dispatcher, schema output via the fake adapter with recorded fixtures, streaming `say` text as job events; verify pytest: "what's next?" on a seeded board answers with the desk's waiting items, a question-only turn creates no rows outside the conversation tables
- [x] 4.2 Proposals: action cards with rendered summaries, spend proposals get a quote via the quote operation, citations validated against `pack_entries` (unknown ids dropped); verify pytest: proposal stored with summary, spend proposal carries quote id and price, fabricated entry id removed
- [x] 4.3 Confirm and dismiss: author only, 10-minute expiry, quote re-read with `needs_reconfirm`, approval then run for spend, refusals stored with the API error body; verify pytest for each scenario in `specs/copilot` (task moved via confirm, artist approve refused naming the permission, gate refusal, changed quote → reconfirm, dismiss → nothing changes)

## 5. Copilot panel (web)

- [x] 5.1 App-shell drawer per screen 16: context line, log with streamed replies, suggestion chips per page, input; hidden for clients; verify Playwright: open on the board, ask "What's next?", see the answer with a link; signed in as a client, no Copilot button
- [x] 5.2 Action cards (summary, inputs, quote block, Confirm/Dismiss, result or refusal) and citation links to pack entries; verify Playwright: ask to move a task, confirm, board shows it moved; ask to render a final keyframe, card shows price and nothing runs until Confirm (mock provider job appears only after); citation link opens the entry page

## 6. MCP server

- [x] 6.1 Mount the Streamable HTTP MCP server (tool annotations from agent-security 3.2 `policy.mcp_annotations`) at `/api/mcp` behind the bearer middleware, register catalogue tools with annotations, `approve_quote` requiring the `generate` scope, errors carrying the API status and body; verify pytest with the MCP client SDK against the test app: no token → 401, list tools, create project, artist token approve → forbidden error, generate returns a quote without running, approve with a read/write-only token refused, approve with `generate` then run starts a mock job
- [x] 6.2 Verify the MCP endpoint through the web origin rewrite (`<web>/api/mcp`) in a Playwright/API test that lists tools with a token

## 7. Connect Claude (web)

- [x] 7.1 `/settings/connect`: tokens table, new-token dialog (name, scopes, project, expiry), one-time reveal with the Claude Code command and Claude Desktop JSON, Test connection (last call or "no call yet" checklist), Revoke; owners in team mode see all tokens; verify Playwright: create token, value visible once, test shows "no call yet", a `whoami` call with the token makes the test show it, revoke makes the next call 401

## 8. Integration

- [x] 8.1 "Claude makes a film" scenario (and add copilot and MCP cases to agent-security's red-team set, 7.1): an MCP client script with a scoped token creates a project from an idea, drafts the premise and script, lists shots, quotes and approves a keyframe on the mock provider, and rejects a take with a reason; verify pytest passes with the fake adapter, every step appears in the activity log "via MCP (<name>)", each spend went through `approve_quote`, and traces exist for the jobs
- [x] 8.2 Write `docs/mcp.md` (connect, scopes, tools, spending rules, revocation); verify the documented `claude mcp add` command shape matches what the settings page generates

## Workflow follow-up

- Archive the change after verification.

# Studio over MCP: connect Claude

Studio is an MCP server. Claude Code, Claude Desktop or any other MCP client can read your projects and work
on them with your role and the token's scopes. Every tool call is a normal Studio API call made as you, so
roles, gates, budget caps and quotes apply exactly as they do when you click a button. Each call is written to
the activity log as "via MCP (<token name>)" and to the agent calls log.

## Connect

1. In Studio open **Settings → Connect Claude** and make a token. Give it a name (for example "Claude laptop"),
   choose its scopes, and optionally bind it to one project and give it an expiry date.
2. The token's value (`stu_` followed by 43 characters) is shown **once**. Studio stores only a hash of it and
   cannot show it to you again. Copy it straight into your client.
3. Add Studio to your client. The settings page gives you both snippets with your address and value filled in:

Claude Code:

```sh
claude mcp add --transport http studio https://studio.example.com/api/mcp --header "Authorization: Bearer stu_…"
```

Claude Desktop (`claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "studio": {
      "type": "http",
      "url": "https://studio.example.com/api/mcp",
      "headers": { "Authorization": "Bearer stu_…" }
    }
  }
}
```

4. Click **Test** on the settings page, or call `GET /api/tokens/whoami` with the token. You should see the
   token's owner, workspace, role, scopes, project and how many tools it can use.

The endpoint is `<your Studio address>/api/mcp` (Streamable HTTP, JSON responses, no session state). The token
goes in the `Authorization: Bearer` header and nowhere else: a token in the URL or in a cookie is ignored, and a
request that carries both a browser session cookie and a token is refused with 400.

## Scopes

A token can do what your role allows **and** what its scopes allow. If you lose a right, for example because an
owner makes you a reviewer, your token loses it on its next request. Permissions that a token may never use are
refused with `403 token_denied`. These include managing members, shares and tokens, workspace and billing
settings, and deleting projects.

| Scope | Lets the token |
|---|---|
| `read` | see projects, the desk, tasks, script and versions, shots, keyframes, takes, quotes, reviews, comments, traces and craft packs |
| `write` | create projects, edit tasks, shots and the script, comment, and move tasks |
| `generate` | make quotes for generation and say yes to them (`approve_quote`), which spends money |
| `review` | give review verdicts, approve versions and gates, and choose takes |

A call that needs a scope the token lacks answers `403` with `error: missing_scope` and names the scope. A token
bound to a project gets `404` for every other project.

## Tools

The tools are Studio's own API operations, each tagged `x-agent-tool` (see "Agent tools, API tokens and MCP"
in `docs/technical.md`). `tools/list` shows only the tools your scopes allow, each with MCP annotations
(`readOnlyHint` for reads). Main ones:

- Projects and desk: `list_projects`, `get_project`, `create_project`, `project_desk`, `list_tasks`, `move_task`
- Writing: `start_writing`, `get_writing`, `list_versions`, `get_version`, `draft_premise`, `draft_script`,
  `revise_script`, `approve_version`
- Shots: `list_shots`, `get_shot`, `update_shot`
- Keyframes and takes: `generate_keyframes`, `generate_final_keyframe`, `list_keyframes`, `get_keyframe`,
  `animate_shot`, `list_takes`, `get_take`
- Quotes: `get_quote`, `approve_quote`
- Review: `get_review`, `review_reasons`, `review_verdict`, `review_queue`, `list_comments`, `add_comment`
- Learning: `get_trace`, `search_packs`, `get_pack_entry`

Every result is `{"status": <HTTP status>, "body": <API response>}`. If the API refuses, the call is returned as
an MCP error that carries the same status and body. For example, a closed gate answers `409 gate_blocked` and
names the approver it is waiting for.

## Spending

Generation never starts from a single call:

1. `generate_keyframes`, `generate_final_keyframe` and `animate_shot` return a **quote** (price, GPU time,
   warnings). A priced quote runs nothing.
2. `approve_quote` with the quote id is the yes. It needs the `generate` scope and your `generation.run` and
   spending rights. Your workspace's budget caps and the agent spending limits still apply.
3. If the quote has expired or the price went up, `approve_quote` answers `409` with `new_quote_id`, and that new
   quote needs its own yes.

Known gap: a quote whose total is 0 USD and that has no warnings still runs at once, as it does in the app. That
is the case for the mock models used in development. Give paid work a price, or treat free work as running
immediately.

The in-app copilot follows the same rule more strictly: it only proposes, and you confirm each action card.

## Revoke

Revoke a token on **Settings → Connect Claude**. Owners can see and revoke every token in the workspace. A revoked
token gets `401` on its next request. When a member is removed from the workspace, their tokens are revoked at
the same moment. Tokens with an expiry date stop working when it passes. **Settings → Connect Claude** also lists
each token's last use, and the agent calls log (`GET /api/agent/calls`) lists every call made with it.

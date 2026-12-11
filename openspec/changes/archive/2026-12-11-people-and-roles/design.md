# Design

## Context

Foundations (see `openspec/changes/foundations/design.md`) provides users, sessions, companies,
organisations, projects, `memberships(company_id, org_id, user_id, role in owner|member)`, RLS on
`company_id`, the job queue, the model gateway with `model_calls`, and a `require(permission)` stub that
allows any member. This change makes that dependency real and adds people. Motivation: proposal.md.
Behaviour: `specs/`.

## Goals / Non-Goals

**Goals:** one permission table that later changes extend without touching this code; a principal object
that sessions now and API tokens later both produce; one usage ledger that LLM calls now and generation
runs later both write to, read by spend reports here and budgets in projects-and-board.

**Non-Goals:** custom roles or per-permission overrides; no-account review links (review-and-approval);
API tokens (copilot-and-mcp); notifications beyond the invitation email (projects-and-board adds an
in-app notification list).

## Decisions

### Principal and effective role
`require(permission, project_param="project_id")` is a FastAPI dependency that resolves a `Principal`
(user_id, company_id, org_id, workspace_role, via=`session`; copilot-and-mcp later adds via=`token` with
scopes that can only narrow). If the route has a project id, the effective role is the `project_members`
role when present, else the workspace role, except that a workspace `client` with no project row gets 404
(not 403) so project existence is not revealed. Then `PERMISSIONS[permission]` must contain the role, else
403 `{"error":"forbidden","permission":...}`. Roles are read from the database on every request (no role
in the session row), so changes apply immediately.
*Alternative:* cache roles in the session. Rejected: demotion must apply on the next request.

### Permission table
`studio/people/permissions.py` holds `PERMISSIONS: dict[str, frozenset[Role]]` and
`register(name, roles, description)` used by later changes at import time; duplicate names fail at start.
Initial table (O owner, P producer, D director, A artist, E editor, R reviewer, C client):

| Permission | O | P | D | A | E | R | C |
|---|---|---|---|---|---|---|---|
| `workspace.manage` (rename, delete) | ✓ | | | | | | |
| `members.view` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | |
| `members.manage` (invite, change role, remove; never owner) | ✓ | ✓ | | | | | |
| `members.manage_owners` | ✓ | | | | | | |
| `projects.view` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓¹ |
| `projects.create` | ✓ | ✓ | ✓ | | | | |
| `projects.edit` (title, settings) | ✓ | ✓ | ✓ | | | | |
| `projects.delete` | ✓ | ✓ | | | | | |
| `content.edit` (write/revise work items) | ✓ | ✓ | ✓ | ✓ | ✓ | | |
| `content.approve` (approve versions, gates) | ✓ | ✓ | ✓ | | | | |
| `generation.run` (start paid or GPU work) | ✓ | ✓ | ✓ | ✓ | ✓ | | |
| `comments.create` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓¹ |
| `shares.manage` | ✓ | ✓ | | | | | |
| `spend.view_all` | ✓ | ✓ | | | | | |
| `spend.view_own` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | |

¹ client: only on projects they hold a role on, and only on shared items (see guest access).
Later changes register finer permissions (e.g. `gates.approve`, `budget.edit`, `prompts.edit`) with
their own role sets; the test that walks the table picks them up automatically.

### Tables (migration 0002)
| Table | Tenant | Columns |
|---|---|---|
| `memberships` (altered) | yes | role becomes enum `role` (7 values); data migration `member`→`producer`; `joined_at`, `invited_by` |
| `project_members` | yes | company_id, project_id, user_id, role, added_by, added_at; unique (project_id, user_id) |
| `invitations` | yes | id, company_id, org_id, project_id null, kind (`email`,`link`), email citext null, role, token_hash, max_uses, uses, expires_at, revoked_at, created_by, created_at |
| `invitation_acceptances` | yes | invitation_id, company_id, user_id, at |
| `shares` | yes | id, company_id, project_id, user_id, item_type, item_id uuid, shared_by, shared_at, revoked_at, revoked_by |
| `usage_events` | yes | id, company_id, project_id null, user_id null, at, source (`llm`,`generation`,`render`,`other`), provider, model, cost_usd numeric(12,6), gpu_seconds numeric, ok bool, ref_kind, ref_id, corrects_id null |

All with RLS as in foundations. `usage_events` gets no UPDATE/DELETE grant for `studio_app` (append-only
enforced by the database). Index `(company_id, at)`, `(company_id, project_id, at)`, `(company_id, user_id, at)`.
Accepting an invitation happens before the acceptor is a member, so the token lookup uses a
`SECURITY DEFINER` function `invitation_by_token_hash(hash)` returning the row and company id; the API then
sets `app.company_id` to that company for the insert.

### Invitations
Token: 32 random bytes, URL-safe, stored as sha256. URL `/invite/{token}`. Email invitations bind to the
email (case-insensitive) and have max_uses 1. Mailer adapter `studio.mail` with `console` (dev: logs the
message), `smtp` (env `SMTP_URL`, `MAIL_FROM`) and `fake` (tests, collects messages). Sending is a job
(`mail.send`, pool `llm`) so a slow SMTP server never blocks the request.

### Solo and team mode
`team_mode = active member count > 1 OR any pending invitation`. Returned by `GET /api/auth/me` as
`workspace.team`. The web app and later changes gate team-only UI on it; the API does not change
behaviour by mode (permissions already allow an owner everything).

### Guest access
Item visibility helper `shares.visible(principal, project_id, item_type, ids) -> set[ids]`: for any
non-client effective role it returns all ids; for client it returns ids with an unrevoked share. Later
changes call it in their list and get handlers, and register their `item_type` names
(`studio/people/item_types.py`) so `POST /shares` can check the item exists in the project.
In this change the only registered item type is `asset`, which proves the mechanism end to end.
Guest-facing endpoints never return internals: team endpoints use permissions a client does not hold.

### Usage ledger
`usage.record(...)` is called by the model gateway after each `model_calls` row (user = the job's
`created_by`, or the request principal for inline calls; project from the call). generation-core and the
render worker will call the same function. Spend report aggregates by SQL `GROUP BY`; CSV export streams
rows. Amounts are stored as reported by the provider; no currency conversion (USD only).

### Endpoints (under `/api`)
| Method, path | Permission |
|---|---|
| GET `/members` | `members.view` |
| PATCH `/members/{user_id}` (role) | `members.manage` (+`members.manage_owners` to set or unset owner) |
| DELETE `/members/{user_id}` | `members.manage` |
| GET, POST `/projects/{id}/members`; PATCH, DELETE `/projects/{id}/members/{user_id}` | `members.manage` |
| GET, POST `/invitations`; POST `/invitations/{id}/revoke` | `members.manage` |
| GET `/invitations/by-token/{token}` (preview: workspace name, role, valid) | anyone |
| POST `/invitations/by-token/{token}/accept` | signed in |
| GET `/me/permissions?project_id=` | signed in |
| GET, POST `/projects/{id}/shares`; POST `/shares/{id}/revoke` | `shares.manage` |
| GET `/spend?from&to&group_by&project_id&user_id&model`; GET `/spend.csv?...` | `spend.view_all` |
| GET `/me/usage?from&to` | `spend.view_own` |
| PATCH `/workspace` (name) | `workspace.manage` |

### Screens (web)
- **Team** (`/team`, team mode only; layout from `studio-design/screens/15-team.png`): members table
  (avatar, name, role select, projects, joined), pending invitations with copy-link and revoke, Invite
  button opening the Invite dialog (email or link, role, optional project, expiry, uses).
- **Accept invitation** (`/invite/[token]`): workspace name and role, then Accept, or Sign up / Sign in
  that returns here.
- **Project members** panel in project settings: add a member with a project role, list shares for
  clients, revoke.
- **Spend** (`/spend`): date range, group-by tabs (Person shown only in team mode, Project, Model),
  totals table, Export CSV; members without `spend.view_all` see "My usage".
- **Settings**: workspace name; "Invite people" entry that is the only team hint in solo mode.
- `useCan(permission, projectId?)` hook over `/me/permissions`, used to hide buttons.

## Risks / Trade-offs

- [A later change checks roles directly instead of permissions] → a test fails if any route outside
  `studio/people` imports `Role` for comparison; review checklist in the plugin docs.
- [Client 404 vs 403 confuses debugging] → the 404 is only for whole-project and item visibility; inside
  a visible project, missing permissions answer 403 with the permission name.
- [Usage recorded twice when a job retries] → the entry is keyed by `ref_kind, ref_id` (the model call id)
  with a unique index, so a retried write is a no-op.
- [Email delivery fails silently] → the inviter always gets the link to copy; the mail job's failure is
  visible in the job list.

## Migration Plan

Migration 0002 adds the enum and tables, converts `member` to `producer`, and keeps foundations'
`owner` rows. Downgrade maps every non-owner role back to `member` and drops the new tables.
Deploy API and web together (the web app reads `workspace.team`).

## Implementation notes

- (pr1, 1.3) Foundations' placeholder permission names were replaced by table names: project list/read
  and asset list/URL and job read use `projects.view`; project create `projects.create`; project update
  `projects.edit`; asset upload `content.edit`; job start/cancel `generation.run`.
- (pr1, 1.3) `require(permission, project_param="project_id", project_from_item=False)` lives in
  `studio.deps`; `Principal` is an alias of the existing `Auth` object (fields `user_id`, `company_id`,
  `org_id`, `workspace_role`, `via`, plus `permission` and `project_role`). `load_project()` re-checks the
  route's permission against the effective role on the project it loads, so routes addressed by an item
  id (`/jobs/{id}/cancel`, `/assets/{id}/url`) are decided by the item's project; such routes pass
  `project_from_item=True` so a project role that grants the permission is not refused at workspace level.
- (pr1, 1.3) 403 bodies keep the usual string `detail` and add `"error": "forbidden"` and `"permission"`,
  so existing clients that show `detail` keep working.
- (pr1, 1.1) Downgrade differs from the Migration Plan above: client and reviewer memberships are deleted
  instead of becoming `member`, because foundations' `member` has full access (privilege widening).
- (pr1, 1.4) Rules where a role is named as data (e.g. a stage's approver role) use
  `studio.people.permissions.role_matches()`; the guard test allows comparisons only inside `studio/people`.
- (pr2, 2.1) Mail settings are `STUDIO_MAIL_BACKEND` (`console` default, `smtp`, `fake`; forced to `fake`
  when `STUDIO_ENV=test`), `STUDIO_SMTP_URL` (`smtp://user:pass@host:587?starttls=1` or
  `smtps://...:465`) and `STUDIO_MAIL_FROM`, following the `STUDIO_` prefix of `studio.config`
  rather than the bare `SMTP_URL`/`MAIL_FROM` named above. `mail.send` takes either a literal
  message or a template name plus parameters rendered when the job runs (`studio.mail.template`);
  invitation emails use the template, so the accept link never sits in `jobs.input`, and an
  invitation revoked before the job runs sends nothing.
- (pr2, 2.3) Token is HMAC-SHA256(secret key, invitation id), not 32 random bytes; the database still
  holds only sha256(token). This lets the Team page copy a pending invitation's link again (design's
  "copy link"), which a random token stored only as a hash cannot do. The database alone still cannot
  accept an invitation. Rotating `STUDIO_SECRET_KEY` ends all outstanding links.
- (pr2, 2.2) `invitation_by_token_hash()` returns only `(id, company_id)`; the API then sets the company
  and reads the row through row-level security. `invitation_acceptances` has primary key
  `(invitation_id, user_id)`. A use is consumed by a guarded `uses = uses + 1 where uses < max_uses`.
- (pr2, 2.4) A project-scoped invitation gives the invitation's role both as the workspace role and as
  the project role (only `client` is limited to its projects by `project_access`). Accepting as an
  existing member changes nothing and consumes no use. New people accept through the normal sign-up
  (which also creates their own workspace) and then accept; the accept response is
  `{company_id, org_id, role, project_id, joined}` and the session's active workspace is switched.
  Refusals answer `{detail, error}` with `error` one of `expired`/`revoked`/`used_up` (410),
  `wrong_email` (403), `not_found` (404). Create also accepts `expires_at` instead of `expires_in_days`.
- (pr2, 4.1) `usage_events.ref_id` is text (provider refund ids are not uuids); `cost_usd` and
  `gpu_seconds` are not null (0 when the source reports nothing); `project_id` has no foreign key so
  spend outlives a deleted project; a check keeps corrections non-positive. `studio_app` holds only
  SELECT and INSERT on it.
- (pr2, 4.2) `gateway.complete(..., user_id=)`: the job context passes the job's `created_by`; inline
  callers pass the request principal. The `model_calls` row and its usage entry are written in one
  transaction. `LLMError(message, cost_usd=)` carries a failed call's charge; an answer that fails schema
  validation keeps the cost it reported. Both are recorded with `ok=false`. `usage.correct()` writes the
  negative entry for a refund.
- (pr2, 4.3) `/spend` and `/me/usage` return one report shape (totals, groups, newest entries up to
  `limit`); `groupings` omits `person` in a solo workspace (the API still answers `group_by=person`).
  CSV text cells that start with `= + - @`, tab or CR are prefixed with `'` (formula injection).
- (prweb, 5.4) The project members panel (members, project roles, a client's shares) is its own page,
  `/p/{id}/members`, reached from a "Members" entry in the project's section bar that shows only in team
  mode, instead of a panel on the project page (projects-and-board turned that page into the board).
  The Assets page hides upload and the demo job when `useCan("content.edit" / "generation.run")` is
  false, so a client sees only the shared stills.
- (prweb, 5.1/5.5) Settings is a link in the slate's tools, not a nav entry. The nav shows Team and Spend
  only in team mode; a solo maker reaches Spend from Settings ("Open spend"), as the solo spec asks for
  no team features in their way. Group-by tabs come from the report's `groupings`.
- (prweb, 5.3) A signed-out visitor who chooses "Create an account" or "Sign in" on an invitation page is
  sent back to it (`?next=`) and the invitation is then accepted without another click. The intent to
  accept is kept in `sessionStorage` by the invitation page's own links, never read from the URL, so a
  crafted link cannot make a signed-in person join a workspace without clicking Accept.
- (prweb, 5.1) The web's people types (`lib/api/types.ts`) are aliases of the generated schema
  (`MemberOut`, `InvitationOut`/`InvitationCreated`, `ShareOut`, `SpendReport`, ...), so a shape change on
  the API fails `pnpm typecheck` after `pnpm gen:api`.

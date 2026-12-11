# Tasks

## 1. Roles and the permission table

- [x] 1.1 Migration 0002 part 1: `role` enum with the seven roles, alter `memberships.role` with data migration `member`→`producer`, add `joined_at`, `invited_by`; `project_members` table with RLS; verify `alembic upgrade head` and `downgrade -1` on the test database and a test that a seeded `member` becomes `producer`
- [x] 1.2 `studio/people/permissions.py`: `Role`, `PERMISSIONS`, `register()` with the initial table from design (duplicate names fail); verify a unit test that registering a duplicate raises and the table matches design
- [x] 1.3 Replace the foundations `require()` stub with the real dependency (Principal, project role over workspace role, client without project row → 404, missing permission → 403 naming it, roles read per request); verify a parametrized pytest that walks every permission × every role against a probe route and expects the table's answer
- [x] 1.4 Guard test: fail if any module outside `studio/people` compares `Role` values directly; verify it passes on the current tree and fails on a planted example
- [x] 1.5 Member routes `GET /members`, `PATCH /members/{user_id}`, `DELETE /members/{user_id}` with last-owner protection and owner-only owner changes; verify tests: unknown role 422, producer sets owner 403, last owner cannot demote or leave, demoted user's next request 403, removed user's next request 404 and their projects keep `created_by`
- [x] 1.6 Project member routes and `GET /me/permissions?project_id=`; verify tests: artist promoted to director on P can use `content.approve` on P only; client lists only their projects; permissions response equals the table row
- [x] 1.7 `workspace.team` in `GET /api/auth/me` and `PATCH /workspace`; verify tests: new sign-up is solo, one pending invitation makes it team, existing projects unchanged after the switch

## 2. Invitations

- [x] 2.1 `studio.mail` adapter (`console`, `smtp`, `fake`) and `mail.send` job handler; verify unit tests with the fake mailer and a failing SMTP stub that marks the job failed
- [x] 2.2 Migration 0002 part 2: `invitations`, `invitation_acceptances`, `invitation_by_token_hash()` security-definer function; verify upgrade/downgrade and a test that the raw token is never stored
- [x] 2.3 Create, list and revoke invitations (email and link kinds, role ceiling, default 7-day expiry, max uses); verify tests: email invite queues a mail and returns the link, producer inviting owner 403, artist cannot list invitations 403
- [x] 2.4 Preview and accept by token (new account path through sign-up, existing account, already-member no-op, email mismatch refused, expired, revoked, used up, project role created when the invitation names a project, acceptor's active workspace switched); verify a pytest per scenario in `specs/invitations`

## 3. Guest access

- [x] 3.1 Migration 0002 part 3: `shares` table with RLS; item-type registry with `asset` registered; `shares.visible()` helper; verify unit tests for client vs non-client visibility and revoked shares
- [x] 3.2 Share routes (`GET/POST /projects/{id}/shares`, `POST /shares/{id}/revoke`) and apply `shares.visible()` to the foundations asset list and asset URL routes; verify tests: client sees only the shared asset, unshared asset by id 404, revoke one keeps others, removing the client from the project revokes all and hides the project, sharing with a non-member 422
- [x] 3.3 Guest exclusion check: client calls to members, spend and invitation routes; verify a test that each answers 403 (or 404 for other projects)

## 4. Usage and spend

- [x] 4.1 Migration 0002 part 4: `usage_events` with RLS, indexes, unique `(ref_kind, ref_id)`, and no UPDATE/DELETE grant for `studio_app`; verify a test that an UPDATE as the app role is rejected
- [x] 4.2 `usage.record()` and the model gateway hook (user from job `created_by` or request principal; failed-but-charged calls recorded with `ok=false`); verify tests with the fake adapter: a job's call records the starter, a retried write is a no-op, a correction adds a negative entry naming the original
- [x] 4.3 `GET /spend` (group by person, project, model; date range; filters) and `GET /spend.csv`, `GET /me/usage`; verify tests: group totals add up to the workspace total, CSV header and project filter, artist gets own usage and 403 on the report, solo workspace report omits person grouping

## 5. Web

- [x] 5.1 Regenerate the API client; `useCan()` hook; sidebar shows Team and Spend only when `workspace.team`; verify Playwright: a fresh solo account sees no Team entry and sees "Invite people" in settings
- [x] 5.2 Team page with members table, role select, remove, pending invitations (copy link, revoke) and the Invite dialog; verify Playwright: owner invites by link as artist → second browser signs up through the link → lands in the workspace as artist → owner sees them in the table
- [x] 5.3 Accept-invitation page for signed-in and signed-out visitors, with expired/revoked messages; verify Playwright for the signed-in path and the expired message
- [x] 5.4 Project members panel with shares for clients; verify Playwright: producer adds a client to a project and shares one asset → client sees only that asset → producer revokes → client sees it gone
- [x] 5.5 Spend page (range, group-by tabs, totals, CSV export) and My usage; verify Playwright: owner exports CSV after a seeded fake model call and the file has the header and one row
- [x] 5.6 Update `docs/technical.md` with the permission table, how later changes register permissions and item types, and the mail settings; verify the documented env vars match `studio.config`

## Workflow follow-up

- Archive the change after verification.

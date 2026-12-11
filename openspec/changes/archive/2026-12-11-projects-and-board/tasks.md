# Tasks

## 1. Templates and stages

- [x] 1.1 Migration 0003 part 1: `project_templates`, `project_stages`, `projects.template_key`/`due_on`, data migration giving existing projects the short film stages; verify upgrade/downgrade on the test database and a test that a pre-existing project gets nine stages
- [x] 1.2 Stage kinds list, four built-in template YAML files, checklist loader for `checklists/<kind>.yaml` (missing file → empty list), and template validation at start-up; verify unit tests: each template loads, music video has no script stage, an unknown kind fails start-up
- [x] 1.3 `POST /projects` with `template` (default short film; stages and current checklists copied; solo owner as approver) and `GET /project-templates`; verify tests: ad project gets ad stages, editing a house template later leaves the project unchanged, solo create with title only works
- [x] 1.4 Stage editing routes (rename keeps kind, add, reorder, soft remove; refuse removal with tasks unless `move_tasks_to` given) and permission registration (`stages.edit`, `templates.manage`); verify tests per scenario in `specs/project-templates` and 403 for a director removing a stage
- [x] 1.5 House templates: save from project, edit, delete, built-ins read-only; verify tests: saved template offered to another member, editing a built-in 403

## 2. Activity log

- [x] 2.1 Migration 0003 part 2: `activity` with INSERT/SELECT-only grants; `activity.record()`; verify a test that UPDATE and DELETE as the app role fail
- [x] 2.2 `GET /projects/{id}/activity` with person, item and date filters, keyset paging, item links via the item-type registry (removed items marked); add `activity.record` calls to people-and-roles project member and share routes; verify tests: filter by person, item history, deleted task shows as removed, client 403
- [x] 2.3 Coverage test that every mutating route under `/projects/{id}` writes an activity row unless explicitly marked; verify it passes for this change's routes

## 3. Stage gates

- [x] 3.1 Migration 0003 part 3: `gate_checks`, `gate_passes`; registries `gate_requirement`, `gate_snapshot`, `current_versions`, `next_steps`; verify unit tests with a fake stage kind registering each
- [x] 3.2 Checklist tick route and pass/reopen routes (approver rule, requirements, approve anyway with reason, 409 listing open boxes), `gates.approve` registration; verify tests for every scenario in `specs/stage-gates` using a fake requirement and snapshot
- [x] 3.3 `gates.require_passed()` with removed-stage skipping and canonical-order fallback, and "needs a look" computed from snapshot vs current versions; verify tests: closed gate → 409 naming it, music-video Treatment pass opens the next stage, changed snapshot version → needs a look, re-pass clears it, reopen closes later stages

## 4. Tasks and notifications

- [x] 4.1 Migration 0003 part 4: `tasks`, `notifications`, `users.task_emails`; task routes (create, edit, assign, move with position, status, soft delete), link validation through the item-type registry, blocked state from `require_passed`, permissions `tasks.edit`/`tasks.assign`; verify tests: cross-project link 422, assign to non-member 422, blocked task cannot go in progress, assignee may change own status
- [x] 4.2 Notifications on assign and on done, email via `mail.send` respecting `task_emails`, notification routes; verify tests with the fake mailer: assign notifies and emails, self-assign sends nothing, mark read lowers the count
- [x] 4.3 `GET /me/tasks` (assigned, solo unassigned, approvable gates; sorted by due date, undated last); verify tests across three projects and a solo workspace

## 5. Budgets

- [x] 5.1 Migration 0003 part 5: `budgets` (append-only), `budget_alerts`, `usage_events.stage_id`; `usage.record(stage_kind=)` resolution; budget routes with history and permissions `budget.view`/`budget.edit`; verify tests: set and raise keeps history, artist 403, solo owner can view
- [x] 5.2 Planned-vs-spent aggregation (per stage and "Other"), post-usage hook creating alerts at 80/100 once per threshold and notifying producers and owners, and `budgets.check()`; verify tests with recorded fake usage: 78→82% one notification, 82→85% none, check reports exceed-by amount

## 6. Desk and home

- [x] 6.1 `GET /projects/{id}/desk` and `GET /home` (current stage, derived next step order, blocked list, recent activity, progress, budget warning, reduced guest view); verify tests: needs-a-look outranks an overdue task, blocked task names its gate, client home lists only their projects without next steps

## 7. Web

- [x] 7.1 Regenerate the API client; home page with project folders, "Needs you" and the New project dialog with template picker (solo: title only); verify Playwright: solo maker creates a project with only a title and lands on its desk
- [x] 7.2 Desk page (stage rail, next step, blocked, activity, budget banner) and the shared Gate panel component (ticks, requirements, pass, approve anyway with reason, reopen); verify Playwright with a fake gate requirement: tick all boxes and pass, then approve anyway with an open box
- [x] 7.3 Board with drag between stage columns and the task drawer (assignee and approver fields only in team mode); verify Playwright: create a task, drag it to the next column, reload and see it there
- [x] 7.4 My tasks page and notification bell; verify Playwright: producer assigns a task → assignee's bell shows 1 → My tasks lists it first by date
- [x] 7.5 Activity page, Budget page and Stages editor; verify Playwright: rename Premise to Concept and see it on the desk; set a budget and see planned vs spent; activity shows both changes
- [x] 7.6 Document the registries (gate requirement, snapshot, next steps, checklists per kind, `activity.record`, `budgets.check`) in `docs/technical.md`; verify every named function exists

## Workflow follow-up

- Archive the change after verification.

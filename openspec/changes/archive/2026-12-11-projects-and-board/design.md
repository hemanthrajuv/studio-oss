# Design

## Context

Builds on foundations (projects, RLS, jobs, web shell) and people-and-roles (`require(permission)`,
permission registry, project roles, item-type registry, `shares.visible()`, `usage_events`, mailer,
`workspace.team`). Motivation: proposal.md. Behaviour: `specs/`. Later stage changes own the content of
each stage; this change owns the frame they plug into.

## Goals / Non-Goals

**Goals:** a stage model stable enough that every later change refers to stages by **kind**, never by
name or position; registries so later changes add gate requirements, checklists, next steps and item
links without editing this code; one append-only activity table for the whole app.

**Non-Goals:** real-time collaborative board (refetch on focus and after each action is enough);
recurring tasks, dependencies between tasks, time tracking; Gantt or calendar views.

## Decisions

### Stage kinds and templates
Stage kinds are a closed list in code, in canonical order: `premise`, `script`, `breakdown`,
`preproduction`, `music`, `references`, `generation`, `review`, `edit`, `delivery`. Features find "their"
stage by kind. Built-in templates are YAML in `apps/api/studio/projects/templates/`:

| Template | Stages (name → kind, gate, default approver) |
|---|---|
| `short-film` | Premise→premise (Gate A, director), Script→script (Gate B, director), Breakdown→breakdown (Gate C, director), Pre-production→preproduction (no gate), References→references (Gate D, director), Generation→generation (no gate), Review→review (sign-off, director), Edit→edit (sign-off "picture lock", director), Delivery→delivery (sign-off, producer) |
| `ad` | Brief→premise (Gate A, producer), Script→script (Gate B, director), Storyboard→breakdown (Gate C, director), References→references (Gate D, director), Generation, Client review→review (sign-off, producer), Edit, Delivery |
| `music-video` | Treatment→premise (Gate A, director), Music→music (sign-off, director), Breakdown→breakdown (Gate C, director), Pre-production, References (Gate D), Generation, Review, Edit, Delivery |
| `episode` | as short film, Script approver producer (showrunner), default runtime 22 min in project settings |

A template stage is `{kind, name, gate: letter|"signoff"|null, approver: {role}|{user_id}}`.
Checklists are **not** in templates: each stage kind's default checklist is a data file
`studio/projects/checklists/<kind>.yaml` shipped by the change that owns the stage (development-stages ships
`premise` and `script`; preproduction-and-references ships `breakdown` and `references`, and so on).
A kind with no file yet gets an empty checklist. At project creation the template's stages and the
current checklists are copied into `project_stages`, so later edits never reach running projects.
*Alternative:* reference templates live. Rejected: S7 wants per-project edits, and a gate's checklist must
not change under an approval.

### Tables (migration 0003)
| Table | Columns (all tenant tables carry company_id + RLS) |
|---|---|
| `project_templates` | id, company_id, name, description, stages jsonb, created_by, created_at, updated_at (house templates only) |
| `projects` (altered) | + template_key, due_on date null |
| `project_stages` | id, project_id, kind, name, position, gate (text null), approver_role null, approver_user_id null, checklist jsonb (list of strings), removed_at null |
| `gate_checks` | stage_id, idx, checked bool, by, at; pk (stage_id, idx) |
| `gate_passes` | id, project_id, stage_id, passed_by, passed_at, anyway bool, open_checks jsonb, reason, approved_versions jsonb, reopened_at null, reopened_by null, reopen_reason |
| `tasks` | id, project_id, stage_id, title, notes, status (`todo`,`doing`,`review`,`done`), assignee_id null, due_on null, link_type null, link_id null, position numeric, created_by, created_at, updated_at, done_at null, deleted_at null |
| `notifications` | id, user_id, kind, text, link, project_id null, created_at, read_at null |
| `activity` | id, project_id, at, actor_id, via (`app`,`copilot`,`token`,`system`), verb, item_type, item_id, summary, data jsonb |
| `budgets` | id, project_id, stage_id null, credits_usd numeric null, gpu_hours numeric null, set_by, set_at (append-only; current = latest per project/stage) |
| `budget_alerts` | budget_id, metric (`credits`,`gpu_hours`), threshold (80, 100), at; pk (budget_id, metric, threshold) |
| `usage_events` (altered) | + stage_id null |
| `users` (altered, not tenant) | + task_emails bool default true |

`activity` and `budgets` get INSERT and SELECT only for `studio_app`. Stage removal is a soft delete
(`removed_at`) so gate passes and activity keep resolving. Tasks are soft-deleted for the same reason.

### Registries for later changes (`studio/projects/registry.py`)
- `gate_requirement(kind, fn(db, project) -> list[str])`: unmet requirements, shown and enforced on pass.
- `gate_snapshot(kind, fn(db, project) -> dict[item_ref, version])` and `current_versions(kind, fn)`: what
  a pass approved and what is approved now; a pass is "needs a look" when they differ (computed on read).
- `next_steps(kind, fn(db, project, principal) -> list[Step])`: feature-specific next steps for the desk.
- Item links reuse people-and-roles' item-type registry, extended here with `url(item)` and `title(item)`.

### Gate enforcement
`gates.require_passed(db, project_id, kind)` finds the nearest earlier **gated, non-removed** stage by
position (if `kind` itself is absent from the project, by canonical kind order), and raises
`GateClosed(stage)` → 409 `{"error":"gate_closed","gate":"Gate A","stage_id":...}` unless its latest
pass exists and is not reopened. A stage's own gate never blocks work inside that stage; revising after a
pass shows "needs a look" instead. Passing checks: approver (named user, or role match on effective
project role, or owner), `gate_requirement`s empty, all boxes ticked or `anyway=true` with a non-empty
reason. In solo mode the approver UI is hidden and the owner is the approver by rule.

### Desk and next step
`GET /projects/{id}/desk` returns `{stage, stages[{kind,name,gate,state}], next, blocked[], activity[10],
budget_warning}`. `next` takes the first of: a "needs a look" gate or item; a gate ready to pass by this
person; feature next steps for the current stage; the earliest due open task; the current stage's default
action ("Open Script"). Blocked = open tasks in a stage behind a closed gate, plus feature-reported
blocked items. Progress on the home page = passed gates / gated stages.

### Tasks, notifications and email
Assigning (by someone other than the assignee) inserts a notification and enqueues `mail.send` when
`task_emails` is on. Marking done notifies the task's creator if different. Board ordering uses a numeric
`position` (midpoint insert, renumber when the gap gets small). "My tasks" = open tasks with
`assignee_id = me`, plus solo-mode tasks with no assignee created by me, plus gates whose approver is me
and whose requirements are met, ordered by `due_on NULLS LAST, created_at`.

### Activity
`activity.record(db, principal, project_id, verb, item_type, item_id, summary, data=None)` is the only
writer; it takes `via` from the principal (copilot and token principals arrive in copilot-and-mcp). This
change records: project created/renamed, stage edits, checklist ticks, gate pass/reopen, task
create/assign/move/status/delete, project member add/remove and share/revoke (people-and-roles routes get
the call added here), budget set. Reads are keyset-paged by `(at, id)`.

### Budgets
`usage.record()` (people-and-roles) gains `stage_kind` and resolves `stage_id`; the model gateway passes
the stage of the calling feature when known. After each insert a hook computes the project's and stage's
used percent and inserts any newly crossed `budget_alerts` row (the primary key makes it once only), then
notifies producers and owners of the project. `budgets.check(db, project_id, stage_kind, credits,
gpu_hours) -> {remaining, would_exceed, by}` is the function generation-core's quotes call.

### Permissions registered
| Permission | Roles |
|---|---|
| `templates.manage`, `stages.edit`, `budget.edit` | owner, producer |
| `tasks.edit` | owner, producer, director, artist, editor (assignees may change status of their own task with `projects.view`) |
| `tasks.assign`, `gates.approve`, `budget.view` | owner, producer, director (`gates.approve` then also needs the approver rule) |
| `activity.view` | every role except client |
Checklist ticking uses `content.edit`.

### Endpoints (under `/api`)
| Method, path | Permission |
|---|---|
| GET `/project-templates` | `projects.create` |
| POST `/project-templates` (from a project), PATCH, DELETE `/project-templates/{id}` | `templates.manage` |
| POST `/projects` (+ `template`) | `projects.create` |
| GET `/projects/{id}/stages` | `projects.view` |
| POST, PATCH, DELETE `/projects/{id}/stages[/{sid}]`, POST `/projects/{id}/stages/reorder` | `stages.edit` |
| PUT `/projects/{id}/stages/{sid}/checks/{idx}` | `content.edit` |
| POST `/projects/{id}/stages/{sid}/pass`, `/reopen` | `gates.approve` + approver rule |
| GET `/projects/{id}/desk`, GET `/home` | `projects.view` / signed in (guest view reduced) |
| GET, POST `/projects/{id}/tasks`; PATCH, DELETE `/tasks/{id}`; POST `/tasks/{id}/move` | `tasks.edit` (`tasks.assign` to change assignee) |
| GET `/me/tasks`, GET `/notifications`, POST `/notifications/{id}/read`, POST `/notifications/read-all`, PATCH `/me/settings` | signed in |
| GET `/projects/{id}/activity` | `activity.view` |
| GET `/projects/{id}/budget`, GET `/projects/{id}/budget/history` | `budget.view` |
| PUT `/projects/{id}/budget` | `budget.edit` |

### Screens (web; layouts from `studio-design/screens/01-desk.png`, `02-board.png`)
- **Home** (`/`): project folders (title, logline when known, progress bar, stage, due, next step) and the
  "Needs you" list; New project dialog with a template picker (built-ins + house templates; solo: title
  only, template under "More options").
- **Desk** (`/p/[id]`): stage rail with gate state, next step card, blocked list, recent activity, budget
  warning banner.
- **Board** (`/p/[id]/board`): stage columns, draggable cards (dnd-kit), task drawer with assignee (team
  only), due date, status, item link, notes.
- **Gate panel** (component used by stage pages): checklist with tick names, requirements, Pass /
  Approve anyway dialog with reason, passes history, Reopen.
- **My tasks** (`/tasks`), **Activity** (`/p/[id]/activity`, person filter in team mode only),
  **Budget** (`/p/[id]/budget`), **Stages editor** (`/p/[id]/settings/stages`), **House templates**
  (`/settings/templates`), notification bell in the top bar.

## Risks / Trade-offs

- [Features forget to call `activity.record`] → a test walks every mutating route registered under
  `/projects/{id}` and asserts an activity row appears; routes can opt out only with an explicit marker.
- [Gate enforcement scattered] → features call `require_passed` in their service layer; a test per
  stage change hits one write endpoint before the gate passes and expects 409.
- [Numeric positions drift] → renumber the column when the gap falls under 1e-6; test covers 60 inserts
  at one spot.
- [Budget hook slows every usage write] → two indexed aggregate queries per write; if it shows in traces,
  move it to a `budget.check` job.

## Migration Plan

Migration 0003 adds tables and columns. Existing projects (foundations and people-and-roles era) get the
short film stages and empty checklists in the data migration. Downgrade drops the new tables and columns.

## Implementation notes

Groups 1-3 (session pb1):
- **Gate names.** `gate` is the gate's display name everywhere (template YAML, `project_stages.gate`, API):
  "Gate A", "Sign-off", "Picture lock", or null for a stage without a gate, instead of a letter or
  `"signoff"` plus a separate label. One column carries both "is there a gate" and what to call it, and the
  409 body names the gate as people read it.
- **Template YAML** keeps the design's nested approver (`approver: {role: director}` or `{user_id: ...}`);
  the API flattens it to `approver_role` / `approver_user_id`. House templates store the nested form.
- **`projects.settings jsonb`** (migration 0003_1) holds template defaults such as the episode's
  `runtime_minutes: 22`; the design names "project settings" but no column existed.
- **Checklists** are copied only for stages that have a gate (a stage without a gate has nothing to tick).
  `checklists/<kind>.yaml` may be a list of strings or `{checks: [...]}`.
- **Solo approver.** In a solo workspace (one member, no pending invitation) a new project's gated stages
  name the creator as approver (`approver_user_id`), matching "the maker as every stage's approver"; in team
  mode the template's role approvers are kept. Owners can pass any gate either way.
- **Rename vs other stage edits.** The spec lets a director rename a stage, while design gives `stages.edit`
  to owner and producer only. `PATCH /projects/{id}/stages/{sid}` therefore needs `projects.edit` for a
  name-only change and `stages.edit` for gate or approver changes; add, reorder and remove need
  `stages.edit` (a director removing a stage gets 403).
- **Stage contents.** `registry.stage_items(kind, fn)` lets a feature say what work a stage holds
  ("2 script drafts"); removal is refused (409 `stage_not_empty`, naming tasks and items) unless
  `move_tasks_to` is given. Work items belong to a kind, not a stage, so they stay on record.
- **Error bodies.** Domain errors render as `{detail, error, ...}` through one handler
  (`studio.projects.errors.ApiError`): `gate_closed {gate, stage_id}`, `open_checks {open}`,
  `unmet {unmet}`, `not_approver {approver}` (403), `stage_not_empty {tasks, items}`.
- **Re-passing.** A gate that is passed and not "needs a look" refuses another pass (409
  `already_passed`); passing a "needs a look" gate inserts a new pass and keeps the old one.
- **Activity coverage markers.** Mutating routes under `/projects/{project_id}` carry `@activity.logged`
  or `@activity.not_logged("why")`; `tests/test_activity.py` fails for an unmarked route and probes each
  of this change's logged routes for a new row. Routes of earlier changes not yet marked are listed in the
  test's `PENDING` map with their owner, and the list can only shrink. `activity.register_link(item_type,
  fn)` resolves an entry's title, URL and removed state (stage, gate and project are registered here).
- **E2E fakes.** `STUDIO_E2E_FAKES=1` (refused when `STUDIO_ENV=prod`) gives `premise` a three-box
  checklist when no real file exists and replaces its gate requirements with one that is unmet while the
  project title contains "[hold]", for the web gate-panel Playwright test.

Groups 4-6 (session pb2):
- **Current stage.** The desk's current stage is the first gated stage whose gate has not passed (ungated
  stages before it are walked past); with every gate passed it is the last stage.
- **Notifications are per workspace.** `notifications` carries `company_id` with row-level security like
  every tenant table, so the bell lists the active workspace's notifications only.
- **`tasks.assigned_by`.** Added so "marking done notifies the producer who assigned it" (spec) can reach
  the assigner when they are not the creator; done notifies both, once each, never the person acting.
- **Assigning without `tasks.assign`.** Anyone with `tasks.edit` may take an unassigned task or let go of
  their own (the spec's self-assignment); giving a task to someone else or taking it away needs
  `tasks.assign`. The assignee must be able to see the project (a client needs a project role), else 422
  `bad_assignee`. An assignee with only `projects.view` may change the status of their own task.
- **Blocked tasks.** A task whose stage sits behind a closed gate can be created, edited and moved, but not
  set to in progress, in review or done (409 `gate_closed`); moving back to to do is always allowed.
- **Board read.** `GET /projects/{id}/tasks` needs `projects.view` (reviewers can read the board); a
  client sees only tasks given to them.
- **Move.** `POST /tasks/{id}/move {stage_id, before_id?, after_id?}`: `before_id` is the task that ends up
  directly above, `after_id` the one directly below; neither puts the task at the bottom of the column.
- **My tasks gates.** Per project only its current gate is listed (the first gated stage not passed), when
  the person passes the approver rule and holds `gates.approve`, and no gate requirement is unmet.
- **Router mounting.** `studio/projects/board.py` lists this side's routers so main.py mounts them once.
- **Budget hook.** `usage.record()` takes `stage_kind` (resolved to the project's live stage of that kind,
  else no stage → "Other") and runs `usage.AFTER_RECORD` hooks after a new entry with a project;
  `studio.projects.budgets` registers the alert hook and is imported on first use so job workers get it.
  The model gateway passes the feature's prefix as the stage kind ("script.write" → script). A
  correction keeps the original's stage. Alerts are evaluated against the project budget and the entry's
  stage budget; raising a budget adds a row, so its thresholds can fire again.
- **Budget rows.** `GET /projects/{id}/budget` lists stages with a budget or spend (live stages only;
  spend on a removed stage counts under Other). `budgets.check()` and `budgets.warning()` are the entry
  points for generation quotes and the desk banner.
- **Usage hooks are best effort.** Each `usage.AFTER_RECORD` hook runs in a savepoint; an error is logged
  and never loses the usage entry or the model call recorded with it.
- **Desk.** `GET /projects/{id}/desk` adds `locked` and `waiting_for` to each rail stage. The next step's
  task branch takes this person's open, unblocked tasks (solo: also their unassigned ones); blocked tasks
  are listed under `blocked` with their gate. Feature next steps come from `registry.next_steps` for the
  current stage. A client gets stages, current stage and progress only; activity needs `activity.view`,
  the budget banner `budget.view`. `progress` is passed gates / gated stages (0 when nothing is gated;
  null on home).
- **Home.** `GET /home` lists the active workspace's projects the person can see, newest first; "Needs
  you" holds open tasks, gates to pass, gates that need a look and budget warnings, earliest due first.
  Loglines come from `desk.logline(fn)` registrations (none yet, so null until development-stages adds one).


Group 7 (session pbweb, web):
- **Project layout.** Every `/p/{id}` page sits in one layout (`p/[projectId]/layout.tsx`, `ProjectShell`)
  that loads the project and its stages once (`useProject()`) and shows the project rail: Desk, one link per
  writing stage named by the stage's own name, Board, Activity, Budget, Assets, Stages. The foundations
  asset list moved from `/p/{id}` (now the desk) to `/p/{id}/assets`.
- **Desk rail picks a gate.** Clicking a stage in the desk's stage rail shows that stage's gate panel, not
  only the current stage's, so a passed gate can be read or reopened from the desk.
- **Shared gate panel** (`components/board/GatePanel.tsx`) is embedded by the writing pages
  (`stageKind=`). Ticks show at once and save in the background; Pass waits for unsaved ticks first, or a
  quick pass right after the last tick met a 409 `open_checks` for a box the person had ticked.
- **Board columns are stages**, as the spec says, not the mock's status columns; status is a field in the
  task drawer. Moves send `before_id` = the card above and `after_id` = the card below.
- **Drawer approver.** Tasks have no approver of their own, so the drawer's team-only "approver field" is
  the read-only approver of the gate the task's stage ends in (changed in the Stages editor); solo hides it.
- **House templates page** at `/settings/templates` (rename and delete, `templates.manage`); saving a
  project's stages as a house template sits in the Stages editor.
- **Client.** `api.put` was added to the shared fetch client for check ticks and budgets. All board shapes
  are aliases of the generated schema (`src/lib/api/board.ts`).

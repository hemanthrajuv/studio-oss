# Proposal

## Why

After people-and-roles, a workspace has members and permissions but a project is still only a title.
A film needs a shape (the stages its type goes through), a place to see where it stands, work with owners
and dates, gates that stop it moving on until the right person approves, a record of who changed what,
and money against a plan. Every later stage change (development, pre-production, generation, review,
edit) plugs into these.

## What Changes

- Four built-in project templates (short film, ad, music video, episode), each a list of stages with a
  gate, a named approver and a checklist; house templates saved by a producer; a project copies its
  template's stages at creation and they can be renamed, removed and reordered per project.
- Project desk: where the film stands, the next step, what is blocked, and recent activity; the
  workspace home lists projects with progress and a "Needs you" list.
- Project board: one column per stage, task cards linked to a scene, shot or asset, dragged between
  columns.
- Tasks with an assignee, a due date, a status and a linked item; the assignee is notified in the app and
  by email; "My tasks" lists everything waiting on me sorted by date, and works as a plain to-do list
  for a solo maker.
- Stage gates: each stage names its approver (a role or a person); passing a gate records who, when, the
  checklist state and the approved item versions; approving with open boxes needs "approve anyway" and a
  reason; later stages refuse work until the gate before them has passed; a gate whose approved inputs
  change shows "needs a look".
- Activity log per project, filterable by person, each entry linking to its item.
- Budgets per project and per stage in credits (USD) and GPU hours, compared with actual spend from the
  usage ledger, with a warning at 80% and at 100%.
- In-app notifications (bell) used by tasks and budgets, and available to later changes.

Use cases delivered: S6, S7, M1, M2, M3, M4, M5, M6 (plan items PM-1 to PM-8).

Out of scope:
- Live-action schedules, stripboards and call sheets (P9 / PM-9, later plugin).
- The content of each stage (premise, script, breakdown, shots...): later changes register their items,
  gate requirements and checklists into the mechanisms built here.
- Hard spending caps and quotes before a run (generation-core: cost-quotes reads the budget from here).
- Workflow templates with prompts and models per step (workflows change); project templates here define
  stages only.
- Frame comments that become tasks (review-and-approval uses the task API from here).

## Capabilities

### New Capabilities
- `project-templates`: built-in and house templates, creating a project from one, and editing a
  project's own stages.
- `project-board`: the project desk (status, next step, blocked items, recent activity), the workspace
  home, and the board of tasks by stage.
- `tasks`: tasks with assignee, due date, status and linked item, assignment notifications, and the
  "My tasks" list.
- `stage-gates`: per-stage approvers, checklists, gate approval records, locking later stages, and
  "needs a look" when a passed gate's inputs change.
- `activity-log`: an append-only per-project record of who changed what and when.
- `budgets`: planned credits and GPU hours per project and stage against actual spend, with warnings.

### Modified Capabilities
(none; `usage-and-spend` from people-and-roles gains a stage attribution column, an implementation
detail that does not change its requirements)

## Impact

- API: new `studio/projects/` modules (templates, stages, gates, tasks, activity, budgets,
  notifications); `POST /projects` accepts a template; usage entries carry an optional stage.
- Database: migration 0003 (`project_templates`, `project_stages`, `gate_checks`, `gate_approvals`,
  `tasks`, `notifications`, `activity`, `budgets`, `budget_alerts`; columns on `projects` and
  `usage_events`).
- Data files: `apps/api/studio/projects/templates/*.yaml` for the four built-in templates.
- Web: new-project template picker, desk, board, task drawer, My tasks, activity page, budget panel,
  stages editor, notification bell.
- Later changes call `activity.record()`, `gates.require_passed()`, register gate requirements and link
  item types, and pass `stage` when recording usage.

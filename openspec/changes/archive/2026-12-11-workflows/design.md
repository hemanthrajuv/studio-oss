# Design

## Context

Foundations gives the Postgres job queue (pools llm, gen, render; leases; SSE), the model gateway
(`model_calls`), RLS on `company_id`, and the `require(permission)` dependency. Earlier changes add the
actions a workflow strings together: premise, script, critique, breakdown (development-stages), cards and
references (preproduction-and-references), keyframes with quotes (generation-core), stage gates
(projects-and-board), the prompt library, evals with rubrics and run traces (learning-loop) and the copilot
(copilot-and-mcp). This change adds no new film action; it orders existing ones. See proposal.md for why.

## Goals / Non-Goals

**Goals:** one engine for both modes; a run is resumable after any restart; a step runs exactly the code a
button runs, with the run starter's permissions; spend can never pass an accepted cap.

**Non-Goals:** a general-purpose DAG language, parallel fan-out inside a run, a graph canvas UI, LangGraph.

## Decisions

### Definition format (JSON, validated by Pydantic)
```json
{"schema": "studio.workflow/1",
 "steps": [
  {"key": "premise", "kind": "dev.premise.draft",
   "prompt": {"prompt_id": "…", "pin_version": null}, "model": "claude-sonnet",
   "after": [], "inputs": {"idea": "project.idea"},
   "gate": {"type": "judge", "rubric_id": "…", "pass_score": 0.7}},
  {"key": "script", "kind": "dev.script.draft", "after": ["premise"],
   "inputs": {"premise": "steps.premise.output"}, "gate": {"type": "human", "stage_gate": "B"}}
 ],
 "defaults": {"max_rounds": 3}}
```
`after` gives order and dependencies; steps run one at a time in topological order (ties broken by list
order). *Alternative:* LangGraph graphs with a Postgres checkpointer (named in scope-and-stack). Rejected for
now: our runs are short linear chains, the job queue already gives durability and retries, and one less
runtime keeps self-hosting simple. The JSON keeps a door open to compile to a graph later.

### Step kind registry
`studio.workflows.registry` holds `StepKind(name, inputs, output_type, paid, prompt_kind, model_kind,
estimate(ctx)->Quote|None, start(ctx)->job_id, output(ctx, job)->OutputRef)`. Each earlier change's service
layer is wrapped by a thin adapter registered here (`dev.premise.draft`, `dev.script.draft`,
`dev.script.critique`, `dev.breakdown.draft`, `pre.cards.draft`, `pre.references.research`,
`gen.keyframes.draft`, `gen.keyframes.final`). Adapters call the same service functions the routes call,
with a request context built for the run starter, so `require(permission)` and RLS apply unchanged. The
catalogue endpoint lists the registry. Edit and delivery steps register later from their own change.

### Tables (migration `workflows_0001`; all tenant tables with `company_id` + RLS policy as foundations)
| Table | Columns (beyond id, company_id, timestamps) |
|---|---|
| `workflow_templates` | name, description, builtin bool, source_template_id, source_version, archived_at, created_by |
| `workflow_template_versions` | template_id, version int, definition jsonb, note, created_by; unique (template_id, version); never updated |
| `workflow_runs` | project_id, template_version_id, mode (`reviewed`,`draft`), state (`running`,`waiting_review`,`paused`,`succeeded`,`failed`,`cancelled`), pause_reason, max_rounds, budget_usd, spent_usd, quote jsonb, accepted_by, accepted_at, started_by |
| `workflow_step_runs` | run_id, step_key, round int, state (`queued`,`running`,`judging`,`waiting_review`,`passed`,`failed`,`cancelled`,`capped`), job_id, output_ref jsonb (`{type, id, version}`), judge_score numeric, judge_reasons jsonb, judge_model_call_id, cost_usd, trace_id, started_at, ended_at; unique (run_id, step_key, round) |

The built-in Film pipeline is not a row per company: it is a code-defined definition exposed with a fixed id
`builtin:film-pipeline` and version tied to the app release; cloning copies it into rows. This keeps every
company on the current built-in without a data migration (S1: no setup).

### Runner
- `workflow.advance` (llm pool) is the only orchestrator. It is enqueued on run start, on any step job
  finishing (the step job's completion hook enqueues it), on judge finish, on gate approval, and on resume.
  It locks the run row (`SELECT … FOR UPDATE`), reads state, and does at most one transition: start the
  next ready step, start judging, open the next round, pause, or finish. Idempotent: re-running it on the same
  state does nothing new (unique `(run_id, step_key, round)` prevents double starts).
- Step jobs are the existing job kinds of each action (e.g. `script.draft`), created with
  `input.workflow = {run_id, step_key, round}` so their output version carries the run in its lineage and
  the run trace (run-traces) groups them.
- Human gates: when a human-gated step's output exists the step goes `waiting_review` and the run
  `waiting_review`. The stage-gates approval service emits an `item.approved` event (activity-log); a
  listener enqueues `workflow.advance` for runs waiting on that item. On advance the run uses the item's
  **approved** version (which may be a later version made by a note).
- Judge: `workflow.judge` calls `evals` scoring with the step's rubric through the model gateway; score in
  0..1, reasons as rubric-line notes. Below `pass_score` → new round with `inputs.revision_notes` set to the
  reasons and `inputs.previous` set to the last output. At `max_rounds` → step `capped`, best round marked
  "needs a look", run `paused` (`round_cap`).
- Reviewed mode treats every judge gate as a human gate too: the judge still scores (advisory, shown next to
  the approve button) but never sends work back. Draft mode treats a human gate as a judge gate when the
  step has a rubric, otherwise it pauses for a human. So no step passes unchecked unless its gate is `none`.

### Money
- Before start, `POST /runs/quote` asks each paid step's `estimate()` (cost-quotes) and multiplies by the
  round cap; the total and the per-step lines are stored in `quote`. Starting a run with paid steps requires
  `budget_usd` ≥ 0 and `accept_quote: true`; `accepted_by/at` recorded.
- Before each paid round, the step's current quote is compared with `budget_usd - spent_usd`; if larger the
  run pauses (`budget`). `spent_usd` is the sum of actual step costs from `model_calls` and generation job
  cost records. The paid step itself still goes through generation-core's quote-and-yes, with the run's
  accepted budget standing as the yes for quotes inside it.

### Copilot drafting
`POST /workflow-templates/draft` enqueues `workflow.draft_template`: the gateway is called with the step
catalogue, the starting template and the description, with the definition JSON schema as output schema.
The result is validated; on failure it retries once with the errors. The job result is a proposal
(definition + diff against the start) — no rows written. The copilot calls the same endpoint (no private
path), and saving uses the normal version endpoint.

### Endpoints (under `/api`)
| Method, path | Permission |
|---|---|
| GET `/workflow-step-kinds` | `workflows.run` |
| GET `/workflow-templates`; GET `/workflow-templates/{id}`; GET `/workflow-templates/{id}/versions/{n}` | `workflows.run` |
| POST `/workflow-templates` (new or clone `{source_id, source_version}`); POST `/workflow-templates/{id}/versions` (`{base_version, definition, note}`); POST `/workflow-templates/{id}/archive` | `workflows.manage` |
| POST `/workflow-templates/draft` (`{description, start_from}`) → job | `workflows.manage` |
| POST `/projects/{id}/workflow-runs/quote`; POST `/projects/{id}/workflow-runs`; GET `/projects/{id}/workflow-runs` | `workflows.run` on the project |
| GET `/workflow-runs/{id}` (steps, rounds, scores, costs) ; SSE via the step jobs' `/jobs/{id}/events` | project member |
| POST `/workflow-runs/{id}/pause` `/resume` `/cancel`; POST `/workflow-runs/{id}/budget` (`{budget_usd, accept_quote}`) | run starter or `workflows.manage` |

Permissions registered in people-and-roles' `PERMISSIONS` table: `workflows.manage` → owner, producer;
`workflows.run` → owner, producer, director. A solo maker is owner of a workspace of one and so has both;
the screens show no role or assignee pickers to them.

### Screens (Next.js)
- `/workflows`: templates list (built-in first, with "Clone"), version count, last edited; "New with
  copilot". Hidden from the sidebar for people without `workflows.run`.
- `/workflows/[id]`: ordered step list; each row shows kind, prompt (picker from the prompt library, live or
  pinned), model (picker from model-settings), gate (none / human / judge with rubric and pass score);
  "Save as version" with note; versions drawer with diff; "Build with copilot" panel showing the proposed
  diff with Accept-into-editor.
- Project: "Run a workflow" dialog on the board (template, version, mode, rounds cap; quote table and budget
  field for paid steps) and `/p/[projectId]/runs/[runId]`: step timeline with rounds, score chips, judge
  reasons, cost vs budget bar, links to output version and trace, Pause/Resume/Cancel, and the reason when
  paused (cap, budget, permission, waiting for Gate B).

## Risks / Trade-offs

- [A step kind adapter drifts from the button's code path] → adapters call service functions, not
  duplicated logic; a parametrized test runs every registered kind with the fake model adapter and the mock
  provider and asserts the output has normal lineage.
- [Judge is lenient or harsh and loops waste money] → hard round cap and budget cap; rounds and scores are
  visible; judge prompts come from the prompt library so they improve through evals.
- [Run acting with the starter's rights after their role is lowered] → the context is rebuilt from the
  starter's current membership at each step; a lowered role fails the step and pauses the run.
- [Duplicate advances racing] → row lock on the run plus the unique round key; tested with two concurrent
  advances.

## Migration Plan

New tables only; no existing data changes. Rollback drops the tables; outputs made by runs remain as
ordinary versions with a dangling run reference in lineage, which the UI shows as "run deleted".

## Open Questions

- Whether workflow templates should also ship inside content packs (YAML) for sharing between installs;
  the definition format already allows it.

## Implementation notes

- Migration id: this is change 13, so the design's `workflows_0001` is revision `0013_1`, chained on the
  committed single head at the time (`0010_1`, evals-and-arena). Tables as designed, plus on runs a
  `template_ref` (template id or `builtin:film-pipeline`), `template_version`, `template_name` and the
  `definition` snapshot the run uses (so a later version never changes a run, and runs of the code-defined
  built-in need no row); and on step runs `step_job_id`, `judge_job_id`, `inputs`, `judge_advisory`,
  `needs_look`, `prompt_version_id`, `model` and `error`. Pause reasons: `round_cap`, `budget`, `permission`,
  `needs_human`, `by_person`, `step_failed`.
- Definition: `gate.rubric_id` is a rubric key (`story-rubric`, `keyframe-basics`), optionally pinned with
  `gate.rubric_version_id`. Input sources are `project.<field>` or `steps.<key>.output`; a step may only take
  the output of a step it comes after (directly or through `after`), and the output type must be one the
  input accepts. Each step kind names the prompt kinds it accepts: the prompt library holds keyframe and take
  prompts only, so the writing kinds take a model setting but no library prompt (a prompt on them is refused).
- Step execution (2.x): a round runs as a `workflow.step` job (`workflow.step.gen` for generation kinds, in
  the gen pool). Inside agent-security's `run_scope` it rebuilds the starter's `Auth` from their current
  membership, checks the kind's permission on the project, and calls the button's route function in-process
  (`run_premise`, `post_draft`/`post_revise`, `post_critique`, `run_breakdown`, `setup` + `draft_card`,
  `start_research`, `keyframes.quote_drafts`/`quote_final` + `quotes.accept(via="workflow_run", run_id)`).
  The jobs that route queues are tagged `input.workflow = {run_id, step_key, round, prompt_version_id, model}`,
  held back from the pool workers (`run_after = infinity`, one attempt) and run inline by the step job, so the
  run's scope covers the job's own code too (the design had them run by the pool workers, outside any scope).
  A text model setting replaces the job's `model` input. Work versions are insert-only and the stages' jobs
  write `lineage.job_id`, so an output's run, step, round, prompt version and model are read through that job
  (`steps.provenance`); traces of the round's jobs get `traces.workflow = run id`.
- Revised rounds add the judge's reasons to the previous version as open notes ("Judge: …") and call the
  revise path (premise and cards `from_version_id`, `script/revise`, breakdown re-run), which answers open
  notes as it does a person's. Critique, references and keyframes are not revisable: a later round re-runs.
- Prompts per step: no current action resolves its prompt through the prompt library (writing renders its
  own briefs; keyframes assemble the shot prompt), so every kind lists no prompt kinds and a prompt on a
  step is refused. Per-step choice is the model. A kind gains prompt kinds when its action takes a pin.
- Paid kinds: `estimate()` makes the same quotes inside a savepoint and rolls them back, so the price is the
  real quote's. Each quote's spend passes `run_scope.check("spend")` before it is accepted; free quotes are
  accepted when made (generation-core) and their jobs are taken from the quote. Licence warnings are never
  acknowledged by a run: a quote that needs one refuses and the run waits for a person.
- Templates (3.1): the built-in is `builtin:film-pipeline` version 1, validated at first use; its human gates
  name the stage gates (Gate A premise, B script, C breakdown, D references) and the premise and script gates
  carry `story-rubric` at 0.7 so a draft run judges them. Saving to it is 409 `builtin_read_only` with a
  `clone` offer; a stale `base_version` is 409 `version_conflict` with the latest version; an invalid
  definition is 422 `invalid_definition` with `problems` (step, field, problem). Archived templates are hidden
  from the list and refuse new versions and runs.
- Copilot drafting (3.2): `POST /workflow-templates/draft` (`workflows.manage`) queues the job with no project;
  the model answers in the definition's JSON schema (Pydantic's, with `$ref`s inlined), through the gateway as
  agent `workflow.draft_template` (agent-security's policy). The result is `{valid, definition, diff: {added,
  removed, changed (field by field), order_changed}, problems, attempts, start}`. The route is tagged as the
  catalogue tool `draft_workflow_template` (kind `write`, so a copilot proposal needs the person's yes).
- Runs (4.x): `workflow.advance` is queued at most once per run at a time (a queued one is reused), locks
  the run row and takes one transition, then queues itself again. A finished round goes `judging` (output
  made); the advance passes it (gate none), sends it to `workflow.judge`, or sets `waiting_review`. Below the
  pass score the round is `failed` (refusal `sent_back`) and the next round starts with `inputs.previous` and
  `inputs.revision_notes`; the cap counts judged rounds, and on a tie the latest best round needs a look.
- Waiting for review passes when the round's item gets an approval of that version or a later one (a version
  made from a note), when the named stage gate passes after the round ended, or, for outputs with neither
  (critique, references, keyframes with no stage gate named), when the starter or a manager resumes the run.
  An approval made before the run's round is not a review of it. Approvals wake waiting runs through
  `docs.on_approved` (premise, script, breakdown, card) rather than an activity-log event.
- Resume after a round cap passes the best round (the person's decision); after a failed round it tries
  again as a new round (so a retried step can show more rounds than the cap); after a budget pause it goes on
  only once `/budget` raised the cap enough. A step job that died before starting anything is queued again
  (no spend repeated); one that died after its work began fails the round and pauses `step_failed`.
- Judge (4.4): text outputs go to the gateway as one `Untrusted` part with the rubric's criteria, through
  `review.checks.schema_for/score` (evals' `score()` is pictures only); keyframes are judged with
  `evals.score`. The step's `pass_score` decides, and a failed critical criterion never passes. Judge cost
  is added to the round's cost and the run's spend.
- Request models are named `Workflow…In` to keep OpenAPI schema names unique.
- Run controls (after a security review): pause, resume, cancel and budget take the person's project role,
  not their workspace role; the starter needs `workflows.run` still, anyone else `workflows.manage`.
  Accepting a waiting output with no approval to wait for, and passing the best round after a round cap,
  are approvals, so a resume that does them needs `content.approve` (403 otherwise). GET of a run stays open
  to every project member, as the run-record requirement says.
- 5.1: the end-to-end test covers the API side only (copilot draft → saved template → draft run with fake
  judge sent back once → every output version's lineage leads to its run, step, round and a trace grouped
  under the run). The red-team cases for a run output steering a gate pass or overspend are in agent-security
  (st-as1, b7c1c48: tests/test_redteam_workflow_runs.py). Web 3.3, 4.7 and the Playwright half are for the
  web session.
- A refused run action is audited with decision `refused_policy`; the API error code is `run_scope_refused`.
- `GET /workflow-step-kinds` lists `models` per kind (the gateway's priced text models, or the catalogue's image models; [] for none) for the editor's model picker. A round's `trace_id` is its first job's id: resolve it with `GET /jobs/{id}/trace`.
- Web (st-lsweb, 3.3 and 4.7): the editor's model picker lists the kind's `models` with "Workspace default"
  first; no kind has prompt kinds yet, so the prompt column says "Its own brief" (no picker until one does). The
  versions drawer diffs two versions in the browser (`diffDefs`, the same shape as the copilot draft's `diff`),
  since the API serves versions but no version-to-version diff. A save returns only the new version, so the
  editor reloads the template after saving. The board's entry is `BoardWorkflows` (the "Run a workflow" button
  and the three latest runs) under the board's lede, shown with `workflows.run` on the project; the run page
  shows Pause, Accept, Cancel and the budget raise only with `workflows.run` (clients and guests see the run
  read-only, and the API refuses their controls). A round's trace link resolves `GET /jobs/{trace_id}/trace` and
  is shown with `traces.view` only. The 4.7 Playwright runs use test-made templates rather than the built-in
  Film pipeline: the built-in pauses at the breakdown's human gate with no rubric in draft mode, so "finish"
  needs a shorter template (premise and script judged, critique, a paid keyframes step on the mock provider at
  a set price). The draft case's project has Gate A passed on an approved premise (the script step needs it;
  a run does not pass stage gates). In the fake replies, a marker that must reach the judged text goes at the
  start of the reply: the premise job splits a trailing facts block off the body.

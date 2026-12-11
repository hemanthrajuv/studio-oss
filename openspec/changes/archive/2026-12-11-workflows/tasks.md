# Tasks

Security controls come from agent-security (built first): run-scoped writes (3.3), untrusted blocks (2.x), kill switch and audit (6.x), red-team cases (7.x).

## 1. Data and definition

- [x] 1.1 Migration `workflows_0001`: `workflow_templates`, `workflow_template_versions`, `workflow_runs`, `workflow_step_runs` with `company_id`, RLS policies and grants as foundations; verify `alembic upgrade head`/`downgrade -1` and extend the tenant-isolation test so company A sees zero rows of B in each new table
- [x] 1.2 Pydantic model for `studio.workflow/1` with validation (registered kinds, `after` references earlier steps only, no cycles, required inputs connected, judge gate has rubric and pass score); verify pytest cases for each refusal in the workflow-templates spec
- [x] 1.3 Add `workflows.manage` (owner, producer) and `workflows.run` (owner, producer, director) to the role→permission map; verify the role matrix test lists them

## 2. Step kind registry

- [x] 2.1 `StepKind` registry and catalogue endpoint `GET /workflow-step-kinds`; verify pytest that the listing shows inputs, output type and paid marker
- [x] 2.2 Adapters for `dev.premise.draft`, `dev.script.draft`, `dev.script.critique`, `dev.breakdown.draft` calling the development-stages service functions with a run-starter request context; verify a parametrized pytest runs each with the fake model adapter and asserts a new version whose lineage carries run, step, round, prompt version and model
- [x] 2.3 Adapters for `pre.cards.draft`, `pre.references.research`, `gen.keyframes.draft`, `gen.keyframes.final` (with `estimate()` from cost-quotes); verify the same parametrized test with the mock provider, and that paid kinds return a quote

## 3. Templates

- [x] 3.1 Code-defined built-in `builtin:film-pipeline` and template routes (list, get, get version, create, clone, new version with `base_version` conflict check, archive) guarded by `require`; verify pytest: built-in visible to a new company, built-in save refused, clone records source, stale `base_version` → 409, artist → 403, other company → 404
- [x] 3.2 `workflow.draft_template` job and `POST /workflow-templates/draft`: gateway call with output schema, validate, one retry with errors, result is a proposal with diff and no rows written; verify pytest with fake adapter fixtures for a valid draft, a draft fixed on retry, and one still invalid
- [x] 3.3 Web `/workflows` list and `/workflows/[id]` editor (step rows with prompt, model and gate pickers, save as version with note, versions drawer with diff, "Build with copilot" panel); verify Playwright: clone Film pipeline → change the script step's model → save → version 2 listed, built-in unchanged

## 4. Runs

- [x] 4.1 Run creation and quote (`/workflow-runs/quote`, create with `accept_quote` and `budget_usd` when paid steps exist) pinning the template version; verify pytest: no paid steps → no quote needed; paid steps without acceptance → 422; template v4 saved mid-run leaves the run on v3
- [x] 4.2 `workflow.advance` runner (steps run inside agent-security 3.3 `run_scope`) (row lock, one transition, idempotent) starting step jobs with `input.workflow`, plus completion hook; verify pytest: a three-step run with no gates completes, two concurrent advances start a step once, a worker restart mid-run resumes without repeating a finished step
- [x] 4.3 Human gates: `waiting_review` on human/judge gates in reviewed mode and resume on the stage-gate `item.approved` event using the approved (possibly newer) version; verify pytest: approval resumes; a note-created version approved instead is the one passed on
- [x] 4.4 `workflow.judge` using evals rubric scoring (outputs under judgement as agent-security 2.1 `Untrusted` parts, `agent=workflow.judge`), revise rounds with `revision_notes`, round cap → `capped` + best round needs-a-look + run paused; draft-mode human gate without rubric pauses; verify pytest with scripted fake judge scores (0.52 then 0.81 passes; three lows cap)
- [x] 4.5 Budget guard before each paid round and `spent_usd` accounting from `model_calls` and generation cost records, plus `/budget` raise; verify pytest: a step whose quote exceeds the budget left pauses with `budget` and never starts; spend never exceeds the cap
- [x] 4.6 Pause, resume and cancel (cancels running step jobs, keeps outputs) guarded for starter or manager; starter's role lowered mid-run fails the step and pauses; verify pytest for each, plus other company → 404
- [x] 4.7 Run page `/p/[projectId]/runs/[runId]` and "Run a workflow" dialog on the board (mode, round cap, quote table, budget); verify Playwright: start a draft run on the demo project with fake judge and mock provider, see a sent-back round with reasons, cost bar, and finish; reviewed run waits at Gate B until approved

## 5. Integration

- [x] 5.1 End-to-end check (plus agent-security 7.1 cases for a step output asking to approve a gate): copilot-drafted template saved, run in draft mode on a seeded project with fake adapters, every output version linked to its trace; verify one pytest scenario and that `openspec validate workflows --strict` still passes

## Workflow follow-up

- Archive the change after verification.

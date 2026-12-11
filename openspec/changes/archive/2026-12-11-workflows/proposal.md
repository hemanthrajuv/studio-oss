# Proposal

## Why

The film pipeline (premise → script → critique → breakdown → cards → references → keyframes) is hard-wired:
every project runs the same steps with the same prompts and models, and every step waits for a human.
Experts need to set the house standard once (which prompt and which model at each step) and let others
work inside it, and makers want to run the early stages unattended with a judge sending weak work back,
inside a hard cap on rounds and money. The copilot, prompt library, evals and stage gates now exist, so the
pipeline can become data.

## What Changes

- Workflow templates: a workflow is a versioned list of steps; each step names a step kind (an action
  another change already offers, such as "draft script" or "generate keyframes"), the prompt it uses, the
  model it uses, and its gate (human approval, judge, or none).
- A built-in, read-only **Film pipeline** template that mirrors today's stages; admins clone it and change
  the prompt and model per step (W1). Saving a template creates a new version; old versions stay.
- Build a workflow from a plain description with the copilot: it drafts a definition, the admin reviews the
  diff and saves it as a version (W2). Nothing is saved without the admin's save.
- Workflow runs on a project in two modes:
  - **reviewed**: the run pauses at each gated step until the approver approves that output through the
    normal stage or review gate (W3);
  - **draft**: an LLM judge scores each step against a rubric and sends weak work back with its notes, capped
    by rounds per step and a run budget approved up front with a quote (W4).
- A run page showing each step, its rounds, judge scores and reasons, cost against budget, and the outputs
  it created (each a normal versioned item with full lineage).

Use cases delivered: W1, W2, W3, W4 (plan item COP-6).

Out of scope: a visual node-graph canvas (steps are an ordered list with optional "depends on"); branching
and loops other than judge revise rounds; scheduled or triggered runs; running workflows across several
projects at once; sharing templates between companies (packs may carry templates later); new step kinds
beyond those the earlier changes expose (edit and delivery steps join when that change lands).

## Capabilities

### New Capabilities
- `workflow-templates`: versioned workflow definitions (steps, prompt and model per step, gates), the
  built-in film pipeline template, cloning, and drafting a template with the copilot.
- `workflow-runs`: running a template version on a project in reviewed or draft mode, human gates, the
  judge revise loop, round and budget caps, pause, resume and cancel, and the run record.

### Modified Capabilities
(none; existing behaviour of stages, gates, prompts and providers is used as is)

## Impact

- Depends on: `roles-and-permissions` (new permissions `workflows.manage`, `workflows.run`), `project-board`
  and `stage-gates` (human gates), `premise`/`script`/`critique`/`breakdown` (step kinds), `keyframes` and
  `cost-quotes` (paid steps, quotes), `prompt-library` and `evals` (prompt per step, judge rubric),
  `run-traces` (each step traced), `copilot` (drafting a template), `job-monitor` and foundations jobs.
- New code: `apps/api/studio/workflows/` (definitions, step registry, runner, judge, routes), migration for
  the workflow tables, web screens under `/workflows` and the run page in a project.
- New job kinds: `workflow.advance`, `workflow.judge`, `workflow.draft_template` (llm pool).

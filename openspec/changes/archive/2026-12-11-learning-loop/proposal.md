# Proposal

## Why

Review (change 8) now records every rejection with its reason and lineage, but nothing learns from it: the
same prompt keeps making the same mistake, no one can see what a run actually did or cost, and the craft
knowledge that should shape prompts lives in people's heads. About 80% of our discarded generations were
redo rounds; this change turns rejections into tested prompt improvements so a mistake fixed once stays
fixed.

## What Changes

- **Run traces**: one trace per job, made of timed steps (LLM call, generation, judge, person) with model,
  prompt version, tokens, cost, inputs and outputs; opened from any take or keyframe.
- **Prompt library**: prompts by key, model family and scenario, with append-only versions labelled live,
  candidate or retired; exactly one live version each; every output and model call records the version it
  used (fills the `prompt_version_id` that generation-core reserved).
- **Shipped library in git** (amended 2026-12-11): the prompts, prompt versions, rubrics, rubric versions and
  eval cases that ship with Studio live in `library/library.sqlite`, committed to the repository with a
  canonical SQL text twin (`library/library.sql`) so reviews show readable diffs; a check fails on drift or
  a hand-edited file. Postgres keeps only tenant state: each company's live choice, versions made in the
  app, uses, verdicts and eval runs. A maintainer command publishes a winning company version back into the
  file, and it lands through an ordinary reviewed commit. The app never writes the file.
- **Rejection patterns**: flags grouped by reason and prompt into clusters with counts and example takes; the
  copilot suggests a fix and a candidate prompt version can be created from a cluster.
- **Evals**: versioned rubrics, fixed eval sets of saved cases, and eval runs that score a candidate against
  the live version on the same cases; results kept per version; judge-versus-human agreement per rubric.
  A candidate can be promoted only after it wins a run and a person with permission approves. Eval runs that
  spend are quoted first and need a yes. Automatic checks switch from review's built-in rubric file to the
  company's live rubric versions.
- **Model recommendations**: per scenario (kind of shot), a ranking of models that starts from public
  benchmark scores and moves toward the team's approval rate as verdicts accumulate.
- **Content packs**: presets, rubrics, prompt templates, scenarios and benchmark priors as plain YAML or
  Markdown files with a source per entry and a test; a searchable craft index rebuilt from installed packs;
  starter packs (camera, lighting, composition rubric, model templates, scenarios and benchmarks) written
  fresh with sources.
  Pack prompt and rubric entries reach companies through the library (imported by the maintainer command),
  not by copying pack files into each company.

Use cases delivered: L1, L2, L3, L4, L5, L6, L7, O4 (plan items LRN-1 to LRN-7, OSS-4).

Out of scope: replaying a trace step (later); OpenTelemetry export of traces (observability in
open-source-release); automatic promotion without a person; company-private pack authoring in the browser
(packs are files; companies edit prompts and rubrics through the library and evals); a pack registry or
marketplace; the private craft database; benchmark lift publication (open-source-release); the app writing
the library file, or publishing to it from the browser (publishing is a maintainer command and a reviewed
commit); arena comparisons, judge calibration and CI eval regression gates (evals-and-arena).

## Capabilities

### New Capabilities
- `run-traces`: the step-by-step record of every job run, with cost and time, linked from outputs.
- `prompt-library`: prompts and their append-only versions with live, candidate and retired labels, and the
  version recorded on every output.
- `rejection-patterns`: grouping rejection flags into clusters, showing examples, suggesting fixes and
  creating candidate prompt versions from them.
- `evals`: rubrics, eval sets, eval runs comparing a candidate with the live version, the promotion rule,
  judge agreement, and the rubric versions automatic checks use.
- `model-recommendations`: per-scenario model rankings blending benchmark priors with team approval.
- `content-packs`: the pack file format, pack tests, loading and the craft index, and the starter packs.

### Modified Capabilities
(none)

## Impact

- API: packages `studio.traces`, `studio.prompts`, `studio.patterns`, `studio.evals`, `studio.modelpicks`,
  `studio.packs`, `studio.library`; one migration; a tracer used by the job runner, model gateway and generation runs; a
  `prompt_version_id` column on `model_calls`.
- Workers: job kinds `patterns.suggest` (llm), `evals.run` (llm and gen), `packs.sync` (llm pool, light).
- Web: Prompt library and prompt page, Model picks, Evals & rubrics, Feedback (clusters), Traces and trace
  page, pack entry page; "Open the full trace" and "Model pick for this shot" on the take page.
- Packs: `packs/camera-presets`, `packs/lighting-presets`, `packs/composition-rubric`,
  `packs/model-templates`, `packs/scenarios`; generation-core's `packs/camera-basics` is folded into
  `camera-presets`.
- CLI: `python -m studio.packs test|index`; CI runs pack tests.
- Library: `library/library.sqlite` and `library/library.sql` (committed), `library/README.md`,
  `.gitattributes` (SQLite diff driver), `make setup` (sets the driver's `git config`), and
  `python -m studio.library build|dump|check|import-packs|import-defaults|publish`; `make test` runs
  `library check`. The API image ships the file read-only (`STUDIO_LIBRARY_PATH`).
- Depends on: review-and-approval (verdicts, flags, auto-checks, events), generation-core (lineage,
  quotes, model settings and licences, preset entries), people-and-roles (permission registry).

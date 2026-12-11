# Proposal

## Why

Learning-loop gives one eval shape: a candidate prompt against the live one, scored by an LLM judge whose
agreement with people is only reported. That leaves three gaps: nothing stops a code or prompt change from
quietly making outputs worse (no regression gate in CI), the judge that decides promotions is never checked
against human labels, and much of what makes a take good is taste that a rubric misses but a person sees in
two seconds when the outputs sit side by side. This change adds a CI eval harness, real-model and drift
evals, judge calibration, and a blind pairwise arena whose results feed promotions and model picks.

## What Changes

- **Offline evals**: a harness that replays the library's shipped eval sets through the real prompt,
  parsing and scoring code on the fake adapter and mock provider, using recorded model outputs and judge
  scores; it compares each live library version with its recorded baseline and fails `make test` (CI) on a
  regression or a missing recording. Maintainers refresh recordings with a quoted, explicit `--record` run.
- **Online evals**: runs on real models behind a quote: several variants (prompt versions × models) on one
  eval set, and drift monitors that re-run an eval set on a schedule within a monthly budget approved once,
  flagging a significant drop.
- **Judge calibration and rubric registry**: each judge (judge model, judge prompt version, rubric version)
  is listed with its calibration status; people label a sample of outputs blind per criterion; Studio
  computes agreement, Cohen's kappa and the false-pass rate with confidence intervals and marks a judge
  calibrated when it clears the bar.
- **Arena**: blind pairwise comparison of two outputs (prompt versions, models or takes) for the same input:
  vote left or right, skip, or "both bad" with a reason. Sides are shuffled per voter, identities are hidden
  until the voter has voted, and voters cannot see each other's votes until they have voted. Ratings use
  Bradley-Terry with bootstrap confidence intervals per pool.
- **Arena feeds decisions**: a prompt candidate can be promoted with an eval win or a significant arena win
  over the live version; model picks show arena strength per scenario and blend it into the team rating;
  "both bad" reasons count toward rejection clusters.
- Screens, tables, endpoints, permissions and tests for each.

Use cases delivered: L4, L5, L6 (extended), O5 (offline harness reused for benchmark runs). New use cases to
add to `docs/product-overview.md` (proposed IDs L8–L11): eval regression gate in CI, drift monitors, judge
calibration, arena.

Out of scope: a public arena or voting by clients and guests (client review covers clients); cross-company
or public leaderboards; publishing benchmark lift (open-source-release); learned reward models or
fine-tuning from votes; automatic promotion without a person; replacing auto-checks (they keep scoring every
output); red-team cases (agent-security, which reuses this harness).

## Capabilities

### New Capabilities
- `offline-evals`: the CI eval harness: shipped eval sets replayed with recorded outputs, baselines,
  regression failures, and the quoted record mode.
- `online-evals`: real-model eval runs with several variants, and drift monitors with a standing budget.
- `judge-calibration`: the rubric and judge registry, blind human labels, calibration metrics and the
  calibrated status.
- `arena`: pools, blind pairwise battles, votes with skip and "both bad", voter anonymity, Bradley-Terry
  ratings with confidence intervals, and significance.

### Modified Capabilities
- `prompt-library`: promotion accepts a significant arena win as evidence, alongside an eval win.
- `model-recommendations`: the team rating blends in arena strength per scenario.

## Impact

- API: package `studio.evals` grows `offline`, `online`, `calibration`; new package `studio.arena`; one
  migration; the fake adapter gains a replay mode keyed by recording.
- Library: tables `eval_baselines`, `judges` and `calibrations` in `library/library.sqlite`; recordings as JSON
  under `library/recordings/`; CLI `python -m studio.evals offline [--record]`.
- Workers: job kinds `evals.monitor` (llm and gen), `evals.label_sample` (light), `arena.rate` (light).
- Web: `/evals` gains Online, Judges and Labelling tabs; `/evals/label/[taskId]`; `/arena` (vote),
  `/arena/[poolId]` (leaderboard); "Compare in arena" on eval runs, takes and model picks.
- Depends on: learning-loop (library file, eval runs, scoring, rubrics, promotion, model picks, clusters),
  takes-and-edits (two-take pairs), review-and-approval (flags), generation-core (quotes, providers),
  people-and-roles (permissions).

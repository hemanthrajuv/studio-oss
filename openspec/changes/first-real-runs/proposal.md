# Proposal

## Why

Two changes are code-complete apart from steps that need the owner, a working GPU or real spending: the first
recorded eval baselines (evals-and-arena 2.4), the first real benchmark run (open-source-release 8.4) and the
release itself (open-source-release 9.1 and 9.2). Each is blocked outside the code: the dev box GPU has an
NVIDIA driver/library mismatch that needs a reboot (the owner's call), and the release steps need the owner's
final go. Moving them here lets both changes be verified and archived, and keeps the owner's steps in one place.

## What Changes

- Holds four tasks moved out of the two open changes, unchanged in what they verify:
  - first baselines and recordings for the shipped eval sets (the `claude_cli` judge plus local ComfyUI);
  - the first GenEval run on one local model, after a library prompt for object scenes and its eval exist;
  - the release workflow run (images, chart, notices, `UPGRADING.md`);
  - the export and creation of the public repository.
- Drops the ArcFace cast-set check from the first benchmark: InsightFace's pretrained recognition weights are
  for non-commercial research only. Its register entry stays, and the CLI keeps refusing it.
- Each step starts only after its stated precondition and, where money, GPU time or publication is involved,
  after the owner's explicit go.
- The moved tasks are ticked in their old changes as "Moved to change first-real-runs (reason)".

## Capabilities

### New Capabilities

None. The behaviour these steps exercise is already specified (`offline-evals` and `online-evals` in
evals-and-arena, `benchmarks`, `self-hosting` and `repo-hygiene` in open-source-release). This change only runs it
for the first time, so it declares `skip_specs`.

### Modified Capabilities

None.

## Impact

- Committed outputs: `library/recordings/<set>/…` and `eval_baselines` rows; `bench/results/<run>/` and
  `docs/benchmarks/index.md`; release images, chart and notices; the public repository.
- Infrastructure: the dev box GPU (needs a reboot to clear the driver mismatch) and local ComfyUI; the Claude
  subscription through the `claude_cli` adapter; the container registry and GitHub for the release.
- No application code changes are planned. A library prompt for object scenes is a precondition of the
  benchmark task; it is authored through the library tool and its own eval, not by this change's code.

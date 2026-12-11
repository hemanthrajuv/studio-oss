# Design

## Context

The code each step runs already exists and is tested on mocks:
- record mode: `python -m studio.evals offline --record --provider <name>`, which prints a quote and proceeds only on a yes;
- the paired benchmark runner: `bench`, which requires `--yes` after an estimate and writes `bench/results/` and `docs/benchmarks/index.md`;
- the release and export scripts.

The costs for the baselines are estimated in evals-and-arena's design.md ("2.4"):
- generation on local ComfyUI is $0.00 in cash, about 36 stills of GPU time;
- the `claude_cli` judge is $0.00 on the subscription.

The GenEval pin and the ArcFace licence finding are recorded in open-source-release's design.md (8.1 and 8.2). The
library has no prompt for object scenes, so the runner refuses GenEval items for `keyframe.still`.

## Goals / Non-Goals

**Goals:**
- Every step runs on the real path, with no mock or fake adapter, and leaves committed, reviewable outputs.
- Each step has one stated precondition and one owner decision, recorded in this change's tasks.

**Non-Goals:**
- New application features.
- The ArcFace identity benchmark, which waits for a commercially usable face model or a licence.
- Paid API judging. `claude_cli` is used; switching to an API key needs a new quote and the owner's yes.

## Decisions

- **Order.**
  1. Baselines (needs the GPU fixed).
  2. The object-scene prompt and its eval, then the GenEval run (needs the GPU, and its estimate approved).
  3. The release workflow (owner's go).
  4. The public export (owner's final go, last, so the public repository starts from a tree whose baselines and
     benchmark page are committed).
  Alternative: publish first and add results later. Rejected, because the docs page would ship empty.
- **The GPU reboot is the owner's.** The dev box is shared by several lanes. A reboot stops their runs, so no
  session reboots it. The tasks name it as a precondition instead of a step.
- **The ArcFace entry is kept but not run.** Dropping it from the register would lose the licence finding; the CLI
  already refuses entries without a harness adapter.
- **Old tasks are ticked as moved.** "- [x] N.N Moved to change first-real-runs (reason)" lets the two old changes
  pass verification and be archived while nothing is lost.

## Risks / Trade-offs

- [The driver mismatch persists after a reboot] → The baseline and benchmark tasks stay open. Nothing else in
  either old change depends on them.
- [The GenEval lift is negative or small] → It is published the same way. The results writer and its test already
  cover a negative-lift run.
- [The `claude_cli` subscription hits a usage limit mid-record] → Record mode writes only after a full set
  succeeds, so a rerun starts that set over.

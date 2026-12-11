# Tasks

## 1. Data and permissions

- [x] 1.1 Migration: `eval_runs` (`mode`, `variants`, `monitor_id`, `stopped_reason`) and `eval_results.variant` as text; new tenant tables `eval_monitors`, `eval_settings`, `company_judges`, `label_tasks`, `label_items`, `labels`, `calibrations`, `arena_pools`, `arena_contenders`, `arena_battles`, `arena_votes` (no UPDATE/DELETE grant), `arena_ratings` with company_id RLS; verify upgrade/downgrade succeed, the isolation test covers every new table, and an UPDATE of an arena vote fails
- [x] 1.2 Library schema bump: `eval_baselines` and `judges` tables in `studio.library` (build, dump, check know them); verify pytest: dump → build → dump identical with rows in both tables, and `library check` passes on the repo
- [x] 1.3 Register `arena.vote`, `arena.manage`, `evals.label` with people-and-roles `register()`; verify the permission-table test lists them per role and a client gets 403 on `/arena/pools` and `/label-tasks/{id}/next`

## 2. Offline evals

- [x] 2.1 Replay mode for the fake adapter (recordings keyed by prompt version, model, rendered messages and schema) and judge replay keyed by the generation request digest; verify pytest: a recorded case replays byte-identical output, a changed rendered prompt raises "missing recording" naming the case and the record command
- [x] 2.2 `python -m studio.evals offline`: run every shipped set on the library-live version (mock provider for generation), compare with `eval_baselines` (tolerance, critical cases), write `eval-report.json`; a pytest runs it in `make test`; verify pytest with fixture sets: unchanged → pass, a patched parser dropping a field → fail naming set, version, both means and the changed cases
- [x] 2.3 `--record --provider <name>`: quote printed from gateway and provider estimates, proceeds only on yes, writes recordings and the baseline through `studio.library`; verify pytest with the fake adapter standing in for the real one: no yes → nothing written; yes → recordings and one baseline row, then the offline run passes
- [x] 2.4 Moved to change first-real-runs (needs the dev box GPU, which has an NVIDIA driver/library mismatch until the owner reboots it, and the owner's approval of the quote; first-real-runs 1.1-1.2)

## 3. Online evals

- [x] 3.1 Variant runs: `POST /evals/runs` with `variants`, per-variant quote, runner stops on budget with results kept; verify pytest on the mock provider: three variants scored side by side; a quote below actual cost stops with `stopped_reason=budget`; no approval → 409 naming the quote
- [x] 3.2 Monitors: quote and create (standing approval recorded), `evals.monitor` job with per-run quote under the monthly budget, `waiting_budget`, next run via `run_after`, pause and resume; verify pytest with a frozen clock: weekly runs enqueue, a month's budget exhausted → skipped and status `waiting_budget`, pause stops enqueueing
- [x] 3.3 Drift: paired bootstrap of per-case differences against the baseline run, drift flag on the prompt and a notification to leads; verify pytest: scripted scores 0.10 lower on the same cases → drift; noise within tolerance → no drift
- [x] 3.4 Web: Runs tab shows variant runs; Online tab (monitors, budget bar, drift flags, create dialog with quote); verify Playwright: create a monitor on the mock provider, see the quote, approve, see the first run listed

## 4. Judges and calibration

- [x] 4.1 Judge identity in `evals.score()` (`company_judges` on first use, shipped `judges` from the library) and `GET /judges`, `/judges/{ref}`; verify pytest: scoring with company rubric v4.1 creates an uncalibrated judge while the library v4 judge shows shipped figures
- [x] 4.2 Label tasks: `evals.label_sample` (stratified from existing results, no spend; quoted scoring run when a judge has none), next item without judge result or others' labels, submit label; verify pytest: the next-item response contains no judge score, a second label by the same person is refused, sampling a judge with results creates no model call
- [x] 4.3 Calibration figures: majority truth, agreement and false-pass with Wilson intervals, kappa with bootstrap interval, per criterion, human-to-human kappa, status against `eval_settings`; verify pytest on fixed labels: 40 labels with known matrix → kappa 0.71, false-pass 6%, calibrated; 12 labels → provisional
- [x] 4.4 Promotion acknowledgement: promoting on a run with an uncalibrated judge needs `uncalibrated_ack`, stored in the promotion evidence; verify pytest: without ack → 409 naming the judge; with ack → promoted and evidence recorded
- [x] 4.5 Web: Judges tab and `/evals/label/[taskId]`; verify Playwright: start a label task on seeded outputs, label three items with keyboard toggles, see the figures update on the Judges tab

## 5. Arena

- [x] 5.1 Pools from an eval run, a variant run or a two-take pair; `arena.prepare` blind copies (metadata stripped, opaque keys); verify pytest: a pool from a 10-case run has 10 battles; the blind copy of a PNG with text chunks and of an MP4 with a title tag carries neither
- [x] 5.2 Battle serving: `/arena/next` (fewest votes first, per-voter shuffle), media endpoint streaming the blind copy, reveal endpoint only after own vote or skip; verify pytest: a scan of every pre-vote response finds no contender id, model name or version label; reveal before voting → 403; two voters can see opposite sides for the same battle
- [x] 5.3 Votes: left, right, skip, both bad with reason; one per voter; tallies, notes and names only after own vote, names only in team mode; verify pytest for each scenario in `specs/arena` (second vote refused, both-bad needs a reason, tally hidden before voting)
- [x] 5.4 `arena.rate`: Bradley-Terry by MM, bootstrap intervals, left-side win rate, significance with minimum votes and voters; verify pytest with synthetic votes from known strengths: recovered order is correct, intervals cover the true difference in ≥ 90% of 50 seeded trials, 45 votes from one voter in a team of five → not significant
- [x] 5.5 Web: `/arena` list, vote view (synced playback, keys 1, 2, S, B, reason picker, reveal panel) and `/arena/[poolId]` leaderboard; "Compare in arena" on eval runs and model picks, "Compare blind" on two-take pairs; verify Playwright: create a pool from a mock eval run, vote five battles by keyboard, see the leaderboard with intervals; a client sees no Arena item

## 6. Feeds

- [x] 6.1 Promotion on a significant arena win (evidence with pool and ratings snapshot) and the same evidence accepted by learning-loop's `library publish`; verify pytest: no eval win but a significant pool → promoted with arena evidence; a non-significant pool → refused naming the shortfall; publish with arena evidence writes the evidence summary
- [x] 6.2 Model picks: team rating averages approval with arena win probability against the scenario's other models at ≥ 20 decisive votes; ranking shows rating and interval; verify pytest: 25 votes at 70% and 50% approval → 60%; 19 votes → approval only
- [x] 6.3 Both-bad reasons count in rejection clusters with battle links, without creating review flags; verify pytest: three both-bad votes for "looks at the lens" raise each prompt's cluster count by three and the outputs' review state is unchanged

## 7. Integration

- [x] 7.1 End to end on the mock provider and fake adapter: candidate v7 vs live v6 eval run → pool → votes from three seeded voters → significant win → promote → offline run with a new recording passes; verify one pytest scenario and one Playwright run with no real model call
- [x] 7.2 Document offline evals (recording, baselines, tolerance), monitors, calibration and the arena rules in `docs/technical.md` and `library/README.md`; verify the documented offline command runs as written in a pytest

## Workflow follow-up

- Archive the change after verification, after learning-loop is archived (this change modifies its `prompt-library` and `model-recommendations` specs).

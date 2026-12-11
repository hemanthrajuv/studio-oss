# Design

## Context

Learning-loop gives the library file (`library/library.sqlite` with shipped prompts, rubrics and eval sets),
company prompt and rubric state in Postgres, `evals.score()` (the judge), `eval_runs` / `eval_results` for a
candidate-versus-live run behind a quote, judge agreement from auto-checks, `prompt_promotions` with an
`evidence` column, rejection clusters keyed by (reason_code, prompt_key), and model picks per scenario.
Generation-core gives quotes (with tolerance), providers (mock, ComfyUI, bring-your-own-key), and lineage;
takes-and-edits gives two-take pairs; foundations gives the job queue (delayed jobs via `run_after`), the
gateway and the fake adapter. See proposal.md for why; specs/ define behaviour.

## Goals / Non-Goals

**Goals:** one scoring path (`evals.score`) for offline, online, monitor and calibration runs; offline evals
cheap enough to run on every `make test`; arena blindness enforced by the API, not by the page; every
statistical claim shown with its interval and sample size; no new spend without a quote or a standing budget
approved by a person.

**Non-Goals:** public or cross-company arenas; client voting; reward models or fine-tuning; automatic
promotion; per-criterion arena votes (one overall vote keeps voting fast); replacing auto-checks.

## Decisions

### Offline harness (replay, not live)
`python -m studio.evals offline [--set <key>] [--record --provider <name>]` runs each shipped eval set from
the library against the library-live version of its prompt. The LLM adapter is the fake adapter in replay
mode: it answers from `library/recordings/<set>/<case>/<digest>.json`, keyed by sha256 of (prompt version id,
model, rendered messages, output schema). Generation goes through the mock provider, so the real generation
path runs; the judge's answer for a generated output is replayed by the digest of the generation request
(prompt text, settings, references), recorded when that request last ran on a real provider. Each set's
result is compared with its row in the library table `eval_baselines` (set_key, prompt_version_id,
rubric_version_id, judge_key, mean, passed, cases, per_case JSON, tolerance default 0.02, recorded_at): the
run fails when the mean drops by more than the tolerance or a previously passing critical case fails, and
when a recording is missing (message names the case and the record command). It writes
`eval-report.json` and a text summary. A pytest wraps it so it runs in `make test` (CI later).
`--record` is the only path that calls real models: it computes a quote from the gateway's and provider's
estimates, prints it, and proceeds only on `--yes` or an interactive yes; it writes recordings and a new
baseline row through `studio.library` (rewriting `library.sql`). A changed rendered prompt therefore shows as
a missing recording: that is intended, since what the model sees changed.
*Alternative:* promptfoo or DeepEval in CI. Rejected (as in learning-loop): a second runtime with its own
providers; our harness reuses the real code paths.

### Online evals
Learning-loop's `eval_runs` gains `mode` (`compare`, `variants`, `monitor`), `variants jsonb`
(`[{key, prompt_version_id, model}]`), `monitor_id`, `stopped_reason`; `eval_results.variant` holds the variant
key. `POST /evals/runs` with `variants` quotes each variant's generation and judge calls; the runner checks
spend against the approved quote plus its tolerance before each case and stops with `stopped_reason=budget`,
keeping results. Monitors: `eval_monitors` (id, company_id, prompt_key, eval_set_ref, rubric_version_id,
judge_ref, cadence `daily|weekly`, monthly_budget_usd, approved_by, approved_at, baseline_run_id, tolerance,
status `active|paused|waiting_budget`, last_run_at, drift_at). Creating one shows a quote for one run and the
monthly total; the person's yes is the standing approval (recorded). Each `evals.monitor` job makes its own
quote, approves it under the standing approval only if the month's remaining budget covers it (else
`waiting_budget`), runs the live version, and enqueues the next run with `run_after`. Drift = the paired
bootstrap 95% interval of per-case score differences (run minus baseline, same cases) lies wholly below
`-tolerance`; the prompt gets a drift flag and leads get a notification (projects-and-board notifications).

### Judges and calibration
A judge is (judge_model, judge_prompt_version_id, rubric_version_id). Shipped judges live in the library table
`judges` (key, the three parts, calibration JSON: n, agreement, kappa, false_pass, intervals, date); company
judges in `company_judges` (unique on the three parts), created on first use by `evals.score()`.
Calibration: `label_tasks` (id, judge_ref, sample spec, n, status), `label_items` (task_id, output_ref,
inputs snapshot, judge_result jsonb never sent to labellers), `labels` (item_id, labeller_id, criteria jsonb
pass/fail, overall, note, seconds; unique (item_id, labeller_id)), `calibrations` (judge_ref, n, agreement,
kappa, false_pass, intervals jsonb, per_criterion jsonb, human_kappa, status `provisional|calibrated|failed`,
computed_at). `evals.label_sample` samples outputs that already have this judge's results (auto-checks, eval
results), stratified half passes and half fails, so sampling spends nothing; a judge with no results needs a
quoted scoring run first. Truth per item is the labellers' majority (ties dropped); with two or more
labellers per item the page also shows human-to-human kappa as the ceiling. Intervals: Wilson for rates,
bootstrap for kappa. Bar in `eval_settings` (company_id, kappa_min 0.6, false_pass_max 0.10, min_labels 30,
arena_min_votes 30, arena_min_voters 3). A company rubric version makes a new, uncalibrated judge.
An uncalibrated judge does not block promotion: the promote dialog asks for an acknowledgement, stored in
`prompt_promotions.evidence.uncalibrated_ack`.

### Arena
Tables (tenant, RLS): `arena_pools` (id, project_id null, subject_kind `prompt|scenario|shot`, subject_ref,
title, status `open|closed`, created_by), `arena_contenders` (id, pool_id, ref_kind
`prompt_version|model|take`, ref_id, display_name), `arena_battles` (id, pool_id, input_ref jsonb,
a_contender_id, b_contender_id, a_media_id, b_media_id (blind copies), source `eval_run|online_run|take_pair`,
source_ref), `arena_votes` (id, battle_id, voter_id, shown_left `a|b`, choice `a|b|skip|both_bad`,
reason_code null, note, seconds, created_at; unique (battle_id, voter_id); no UPDATE/DELETE grant),
`arena_ratings` (pool_id, contender_id, rating, ci_low, ci_high, wins, losses, both_bad, votes, computed_at).
- **Blindness by the API.** `GET /arena/next` returns the battle id, input and two side tokens only; media
  comes from `GET /arena/battles/{id}/media/{left|right}`, which streams the blind copy. `arena.prepare`
  (render pool) makes those copies with metadata stripped (images re-saved without text chunks, EXIF or
  C2PA; videos re-muxed with `-map_metadata -1 -c copy`) under opaque object keys, so neither URL nor file
  names the model or version. Sides are shuffled per voter by a keyed hash of (battle, voter), stored on the
  vote as `shown_left`. Contender names come only from `GET /arena/battles/{id}` after the caller's own vote
  or skip. A test scans every pre-vote response for contender ids, model names and version labels.
- **Voters anonymised.** Tallies, notes and names on a battle are returned only to a caller who has voted
  or skipped it; names appear only in team workspaces. Solo workspaces show no voter section.
- **Assignment.** Next battle = one the caller has not voted on, fewest votes first, random tie-break.
- **Ratings.** `arena.rate` (debounced after votes) fits Bradley-Terry by the MM algorithm over decisive
  votes (skips and both-bad excluded), anchors the mean at 1000 on an Elo-like scale (400/ln 10 per unit),
  and bootstraps 500 vote resamples for 95% intervals. Significant win of X over Y: the bootstrap interval of
  (X − Y) excludes zero, at least `arena_min_votes` decisive votes directly between them, from at least
  `min(arena_min_voters, members holding arena.vote)` distinct voters. Left-side win rate is shown per pool to
  expose position bias. *Alternative:* online Elo. Rejected: order-dependent and no honest interval;
  Bradley-Terry gives the same scale with intervals from the same votes.
- **Sources.** "Compare in arena" on an eval run (one battle per case per pair of variants), on a two-take
  pair (pool kind `shot`, contenders are the takes; result shown on the take page, no promotion use), and on
  model picks (creates a quoted variant run, then the pool).
- **Feeds.** Promotion: `prompt_promotions.evidence` takes `{arena_pool_id, ratings snapshot}` when the
  candidate has a significant win over the live version; learning-loop's `publish` accepts the same evidence.
  Model picks: team rating = mean(approval rate, arena win probability vs the scenario's other models) when
  the model has ≥ 20 decisive votes in that scenario's pools; the ranking shows rating and interval.
  Rejection clusters: counts are a union of `review_flags` and `arena_votes` with `both_bad` by reason and
  each output's prompt key; no review flag is created, so arena votes never change an output's review state.

### Endpoints (under `/api`) and permissions
New permissions: `arena.vote` (owner, producer, director, artist, editor, reviewer), `arena.manage` (owner,
producer, director), `evals.label` (owner, producer, director, reviewer). Clients and guests get none.
| Method, path | Permission |
|---|---|
| GET `/evals/baselines?prompt` (from the library) | `learning.view` |
| POST `/evals/runs` with `variants` (extends learning-loop) | `evals.run`; paid also `generation.run` and an approved quote |
| GET `/evals/monitors`; GET `/evals/monitors/{id}` | `learning.view` |
| POST `/evals/monitors/quote`; POST `/evals/monitors`; PATCH `/evals/monitors/{id}` (pause, resume, budget) | `evals.manage` and `generation.run` |
| GET `/judges`; GET `/judges/{ref}` (calibration history) | `learning.view` |
| POST `/judges/{ref}/label-tasks`; GET, PUT `/eval-settings` | `evals.manage` |
| GET `/label-tasks/{id}`; GET `/label-tasks/{id}/next`; POST `/label-tasks/{id}/items/{item_id}/label` | `evals.label` |
| POST `/arena/pools`; PATCH `/arena/pools/{id}` (close) | `arena.manage` |
| GET `/arena/pools`; GET `/arena/pools/{id}` (ratings, significance) | `arena.vote` |
| GET `/arena/next?pool`; GET `/arena/battles/{id}/media/{side}`; POST `/arena/battles/{id}/vote`; GET `/arena/battles/{id}` | `arena.vote` |

Job kinds: `evals.monitor` (llm and gen pools, as `evals.run`), `evals.label_sample` (llm pool, light),
`arena.prepare` (render pool), `arena.rate` (llm pool, light). All traced by learning-loop's tracer.

### Screens
- `/evals` tabs: Runs (learning-loop) gains variant runs with side-by-side bars; **Online** (monitors with
  budget bar, last runs, drift flags); **Judges** (registry rows: model, prompt version, rubric version, uses,
  status, agreement, kappa and false-pass with intervals, "Label a sample"); **Offline** (baselines per shipped
  set, recording date, tolerance; read from the library).
- `/evals/label/[taskId]`: one item at a time (output, inputs, criteria pass/fail toggles, overall, note,
  Submit / Skip, progress); no judge score anywhere on the page.
- `/arena`: pools list with "Vote" and progress; vote view `/arena/vote?pool=` (input above, Left and Right
  side by side, synced video playback, A/B flip key, buttons Left, Right, Skip, Both bad with a reason
  picker; keys 1, 2, S, B); reveal panel after voting.
- `/arena/[poolId]`: leaderboard with interval bars, wins, losses, both-bad, votes, left-side win rate,
  significance badge against the live version and "Promote" linking to the prompt page.
- Entry points: "Compare in arena" on eval runs and model picks, "Compare blind" on two-take pairs.
- Solo makers see all of it without voter names or the voter-count rule (their minimum is one voter).

## Risks / Trade-offs

- [Every prompt rendering change needs re-recording] → the message names the command; text prompts are cheap
  to record; generation-heavy sets stay small (≤ 12 cases) and are recorded on local ComfyUI when possible.
- [Recordings go stale as vendor models change] → online monitors catch drift on real models; offline evals
  only guard Studio's own code.
- [Judges calibrated on few labels] → status stays provisional below `min_labels`; intervals are shown.
- [Position bias in the arena] → per-voter shuffle and a visible left-side win rate per pool.
- [Identity leaks through media] → blind copies with metadata stripped and opaque keys, plus a response scan
  test; perceptual style can still give a model away, which the voter-count rule dilutes.
- [Solo maker's own taste decides] → that is the product for a solo maker; team workspaces need several
  voters before a win is significant.
- [Voter fatigue] → fewest-votes-first assignment and keyboard voting; pools close when every pair has
  enough votes.
- [Goodharting the judge] → promotion can also come from the arena, and calibration figures sit next to every
  eval result.

## Migration Plan

One additive migration (new tables and the `eval_runs` / `eval_results` columns). The library gains
`eval_baselines` and `judges` tables through `studio.library` (schema version bump); the first baselines and
recordings are recorded by a maintainer for the starter eval sets. Rollback: drop the new tables and columns;
promotions recorded with arena evidence stay readable as JSON.

## Open Questions

- Should a significant arena win alone be enough to promote, or should it also need a non-losing eval run?
  (Default: alone is enough, as the owner asked.)
- Should an uncalibrated judge block promotion instead of asking for an acknowledgement? (Default: ask.)
- Should clients ever vote in an arena (for example inside client review)? (Default: no.)

## Implementation notes

- **Migration.** Revision `0010_1` chains on `0012_1` (the single head when it was committed). `eval_runs`
  `candidate_version_id`/`live_version_id` became nullable (variant and monitor runs have neither), its status
  check gained `stopped`, and `eval_results.variant` lost its `candidate|live` check (it holds a variant key,
  1-80 characters). `label_items`, `labels` and `arena_votes` are insert-only for the app role. A view
  `arena_cluster_votes` (security invoker) gives one row per both-bad vote and prompt key, which learning-loop's
  clusters count, scoped by project like flags. `arena_pools.status` gained `preparing` (blind copies are made
  before the pool opens) and `arena_contenders.ref_kind` gained `variant`.
- **Library schema 2.** `eval_baselines` and `judges` are new library tables (`user_version` 2). The text twin's
  parser accepts versions 1 and 2, so a version-1 file still loads; `judges.calibration` is the one mutable column.
- **Offline replay.** The harness calls the LLM adapter directly (the fake adapter in replay mode), not the
  gateway, so it needs no database. Generation replays by a provider-independent digest of the request; the
  judge answer is keyed by that digest, the rubric version and the judge model, so changing any of them is a
  missing recording.
- **Variant-run routes.** `POST /evals/quote` (with `variants`), `POST /evals/runs` and `GET /evals/runs[/{id}]`
  stay learning-loop's routes; they check the project first, then delegate through `evalruns.VARIANT_QUOTE`,
  `START_BY_PURPOSE["eval_variants"]` and `RUN_OUT_BY_MODE` to `studio.evals.online`.
- **Budget stop.** Before each judge call the runner compares what the run has spent (generation runs plus its
  model calls) with the approved quote plus 10%; past it the run is `stopped` with `stopped_reason=budget`,
  results so far kept and queued generations cancelled.
- **Monitors.** Each run's quote is accepted for the monitor's approver (`accepted_via = workflow_run`) with
  their *current* role on the project, re-checked with `quotes.may_accept` every run; if they lost the right
  the monitor pauses and they are notified. Creating, raising the budget or resuming is a new approval and is
  checked the same way. A standing approval acknowledges no licence warnings: monitors refuse models with
  warnings, and a run whose model gains one pauses the monitor. The month's spend counts each monitor run's cost, or its quote while still running. The first
  finished run becomes the baseline unless one was given.
- **Revision 0010_2.** The `arena_cluster_votes` view went into `0010_1` after it was first committed; `0010_2`
  (chained on the head at the time, `0013_1`) recreates it with `create or replace`, so databases that applied
  the earlier `0010_1` get it. Its downgrade leaves the view to `0010_1`. The evals job modules
  (`studio.evals.online`, `studio.evals.monitors`) are listed in `studio.jobs.registry.HANDLER_MODULES`.
- **Web: Runs and Online tabs (3.4; st-llweb).** `/evals` has tabs: Runs (learning-loop's compare runs and,
  now, variant and monitor runs as one bar per variant with mean, passed, cost and seconds per output; a
  variant given its own key shows that key) and Online (monitors with a budget bar for the month, drift with
  its interval, recent runs with the baseline marked, Pause and Resume). "New monitor" needs `evals.manage`
  and `generation.run`: prompt, eval set (the prompt's own sets first), picture model, project, cadence and
  monthly budget, then the quote (per run, runs a month, monthly most), then "Approve up to $X a month and
  create", which is the standing approval. A drift notification's `/evals?monitor=` opens the Online tab on that
  monitor. The page keeps polling until a finished first run is recorded as the baseline.
- **Text-set runs (for agent-security 7.3).** `studio.evals.textruns` runs a registered library set on text
  models, scored by code (`register_set(set_key, purpose, run_case, score, input_chars, feature)`; the red-team
  module registers through `studio.agent.redteam.install_online()`, loaded lazily in the API and the worker).
  Generation quotes price only generation runs, so these quotes are written directly (purpose from the
  registration, no runs, items per model from `llm.estimate`); a paid one needs `generation.spend`. The run row
  has `mode='variants'`, `prompt_key='eval-set:<key>'` and an all-zero `rubric_version_id` (the column is not
  null). Outputs are not stored, only length and hash; a case that raises is a result with `passed` null and the
  error named in its criteria. The budget stop is the same as variant runs (quote plus 10%).
- **Judges and labels (group 4).** A run's judge is the configured judge model, judge prompt version `1` and
  the run's rubric version (`eval_runs` has no judge column). Company judges are recorded by a `SCORE_HOOKS`
  hook in their own short transaction. A judge with no scored outputs leaves its label task in `needs_scoring`,
  and the lead runs a quoted eval with that judge and then samples again. There is no separate scoring job for
  labelling. Every label recomputes the calibration and stores a `calibrations` row; a library judge with no
  company labels shows its shipped figures as calibrated. Label items are limited to projects where the
  labeller holds `evals.label`. The registry and figures are company-wide because they show no outputs or verdicts.
- **Every promotion now asks for the acknowledgement** until shipped judges carry calibration figures, since
  the library ships no `judges` rows yet. Promote calls and tests send `{"uncalibrated_ack": true}`.
- **Web: Judges tab and labelling (4.5; st-llweb).** `/evals?tab=judges` lists each judge (rubric version, judge
  model, judge prompt version, uses, status) with agreement and false-pass rate and their 95% intervals; opening
  one shows kappa, per-criterion figures, label tasks and earlier figures. "Label a sample" needs `evals.manage`
  and polls while the sample is being picked. `/evals/label/[taskId]` shows one output and its inputs with the
  rubric's criteria; keys 1-9 toggle a criterion pass/fail, Y/N the overall verdict, Enter submits. The judge's own
  verdict appears only after the label is saved (from the submit response), then Enter moves on. "Make live"
  turns a 409 `uncalibrated_judge` into an explicit "Accept the uncalibrated judge" step that resends with
  `uncalibrated_ack`. Deviation: label items show `case_id`/`eval_set_ref` as their inputs for eval-run outputs
  (asked st-ea1 for the case variables instead).
- **Arena (group 5).** Pools come from compare runs (source `eval_run`), variant runs (`online_run`, one battle
  per case per pair of variants that were both scored) and two-take pairs. A pool made on a run that is still
  going stays `preparing`; viewing it queues `arena.prepare` once the run is over, because the queue has no
  delayed jobs. A failed preparation closes the pool and puts the reason in `stats.error`. Blind copies are new
  `assets` rows with a random key and filename, so they appear in the project's file list under opaque names.
  The default pool title names no contender. Sides come from an HMAC of (battle, voter) with the app secret.
  Both-bad reasons are the review reasons; an unknown code is 422. A both-bad vote inserts the
  `rejection_clusters` row if it is missing (on conflict do nothing); the counts come from `arena_cluster_votes`.
  A "team workspace" means more than one membership; the reveal lists voters only there. The significance
  voter floor is min(`arena_min_voters`, members whose role holds `arena.vote`).
- **Scenario quote.** `POST /arena/scenario-quote` quotes a variant run of the scenario's library prompt
  (else `keyframe.still`) on 2-6 models at the live version, on the prompt's library set, else the newest
  company set; with neither it is 422 `no_eval_set`. The pool follows from the run with `scenario_key`.
- **Feeds (group 6).** `studio/evals/feeds.py` registers a PROMOTE_EVIDENCE provider. It asks only when there is
  no winning eval run, and uses the newest pool on the prompt that holds both the candidate and the live version.
  It rates that pool afresh, and a significant candidate-over-live win becomes the evidence
  (`arena_pool_id`, the significance figures, a ratings snapshot). Otherwise it refuses with
  `arena_not_significant`, naming the shortfall. With no such pool it returns None, so `eval_required` stands.
  `library publish` gained a small hunk: with no won run, it accepts the arena evidence from the newest
  promotion of that version and writes a summary (`via: arena`, votes, voters, rating diff and interval)
  without company ids, names or voters. The team-rating hook fits Bradley-Terry over the decisive votes of
  `subject_kind = 'scenario'` pools with model contenders. It answers only at ≥20 decisive votes for the
  model, and returns the mean of approval and the mean win probability against the scenario's other models
  (the win probability alone when there is no approval yet). These figures are company-wide aggregates.
  Both-bad votes needed nothing new: the clusters view already counts `arena_cluster_votes`.
- **Web: the arena (5.5; st-llweb).** `/arena` lists pools with what is left for you; `/arena/vote?pool=` shows one
  battle at a time with only its input variables and the two blind media URLs, keys 1/2/S/B (B asks for a review
  reason, Enter saves), Space plays both videos together, Enter goes on. The reveal comes from the vote's own
  response; the page clears the voted battle at once so a key press cannot vote on it again while the next loads.
  `/arena/[poolId]` shows ratings with interval bars on one scale, decisive votes and voters, the left-side win rate,
  significant wins, or the closest lead with its shortfall; a contender that significantly beats the live prompt
  version gets "beats live" and a Promote link. "Compare in arena" sits on done eval runs (arena.manage) and on the
  Models page (arena.manage and evals.run, via `/arena/scenario-quote`); "Compare blind" on ready two-take pairs.
  The arena rail item needs `arena.vote`. Not covered by e2e: the Models-page and two-take entry points.
- **Integration (group 7).** `tests/test_evals_e2e.py` is the API half of 7.1. The judge scores both versions
  alike, so the eval run does not win and promotion has to come from the arena. Thirty votes from three
  people make the win significant; the candidate is promoted on that evidence, published live into a copy of
  the library, recorded offline (mock provider, fake judge) and replayed green. 7.1 stays unticked until
  llweb's Playwright half is in. The documented offline commands are run as written by
  `tests/test_evals_docs.py`; the documented single-set example is `redteam`, the only set the repository
  library holds.
- **2.4 waits for the owner's approval (left unticked).** The repository library ships one eval set,
  `redteam` (37 cases, no prompt, so there is nothing to record offline). All five shipped prompts are
  generation prompts (`keyframe.still`, `keyframe.two-shot`, `keyframe.edit`, `take.text-to-video`,
  `take.image-to-video`); none is a text prompt, so the "text prompts on the claude adapter" half has nothing
  to record yet. 2.4 would:
  1. Add starter sets through the library tool: `keyframe.still` (12 cases), `keyframe.two-shot` (12) and
     `keyframe.edit` (12, each with a source still in `media`). Video sets wait on a ComfyUI video workflow,
     at no more than 6 cases each (design: generation-heavy sets stay ≤ 12).
  2. For each set, run `cd apps/api && uv run python -m studio.evals offline --set <key> --record --provider
     comfyui`. It prints the quote, proceeds only on a yes, and writes `library/recordings/<set>/…` plus one
     `eval_baselines` row through the library tool.
  3. Commit the recordings and baselines in a reviewed commit, then run `make test` (offline green, no
     credentials).

  Cost, from the record path's own quote, measured with a no-spend dry run (answer "n") on a 12-case
  `keyframe.still` set:
  - Generation: $0.00 on local ComfyUI. The real cost is GPU time, about 36 stills.
  - Judge (`claude-opus-5-5`, judge prompt v1): $0.00 on the `claude_cli` subscription adapter (an
    included source). On an Anthropic API key it is $0.05 per call from the gateway estimate (895 input
    characters, $4/$20 per MTok), which leaves out the attached picture (about 1.6k input tokens, +$0.01).
    That makes about $0.06 a call: about $2.20 for the 36 cases of the three image sets, and about $2.60
    with two 6-case video sets later.
  - Unlike online runs, offline record mode has no spend stop past the quote. Its `tolerance` is the
    baseline's score tolerance, so the owner approves the quote as an estimate. On `claude_cli` and
    local ComfyUI the cash spend is nil either way.
- **7.1 Playwright half (st-llweb).** `apps/web/e2e/evals-e2e.spec.ts`: candidate v1.1 against live on ten cases
  with mock:image and a tied fake judge, so the eval alone is refused (`eval_required`); "Compare in arena" on the
  run; the owner, a director and an artist vote every battle by keyboard (the candidate's side per battle and voter
  is read from `arena.service.shown_left`, as the pytest does); the board shows 30 decisive votes from 3 people and
  the candidate significantly ahead of live; Promote → "Make live" succeeds on the arena evidence. Deviation from the
  brief: an arena win asks for no uncalibrated-judge acknowledgement (people decided, no AI judge); the
  acknowledgement path is covered by learning-loop-web.spec.ts test 1 (eval win). The pytest half (a1df768) covers
  the library publish and the offline record/replay, which have no web surface.

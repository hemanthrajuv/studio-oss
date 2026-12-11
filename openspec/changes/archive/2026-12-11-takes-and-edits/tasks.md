# Tasks

## 1. Schema and permissions

- [x] 1.1 Alembic migration: `take_pairs`, `takes`, `take_selects`, `batch_edits`, `voices`, `voice_lines`, `audio_clips`, `blocking_runs`, `vendor_prices` with RLS; FK `shots.chosen_take_id`; new columns on `keyframes`, `shots`, `character_locks`; step `video_region_edit`; verify upgrade/downgrade and the extended isolation test pass
- [x] 1.2 Register `takes.edit`, `takes.choose`, `audio.edit` with default grants and item types `take`, `audio_clip`, `voice`, `blocking_run`; verify pytest that an editor can retrim but cannot choose a take, a director can, and the activity route-walk test passes for new mutating routes

## 2. Video takes

- [x] 2.1 `can_animate` check list (extensible for review's `require_open`) with the "chosen keyframe" rule and `output_completed` fired per stored take; pair quote (two items, seeds s and s+1) and `gen.take` jobs with full lineage using the mock provider; verify pytest: "choose a keyframe first", non-chosen keyframe refused naming the chosen one, a pair yields takes A and B with different seeds and lineage fields
- [x] 2.2 Selects (ordered ranges across A and B, validated within each take) and render into a `selects` take via ffmpeg; keep-whole; choose take updating `saved_by` and `reroll_count`; verify pytest with fixture clips: selects total 4.3 s, source takes unchanged, take-whole choice keeps the other take
- [x] 2.3 `render.last_frame` and frame grab making keyframes linked by `source_take_id`; verify pytest that 12B gets a last-frame keyframe from 12A's chosen take at zero cost

## 3. Batch edit

- [x] 3.1 Batch edit quote and one `gen.edit` job per keyframe with the "change only / keep everything else" wording, edits stored as child keyframes, per-item failure and single-item retry; verify pytest with the mock provider: five items, one forced failure keeps four results and its error, retry quotes one item

## 4. Salvage

- [x] 4.1 Ladder from an installed pack entry of `kind: salvage_ladder` or the built-in order, with costs and the source named; verify pytest for default order and a fixture pack reordering it
- [x] 4.2 Free ops retrim, punch-in (with delivery-height warning) and flip as `render.salvage` jobs recorded as zero-cost runs; verify pytest with a fixture clip for each op (duration, crop recorded, mirrored frame) and original unchanged
- [x] 4.3 Flip continuity rules (text, one-sided lock features, screen direction with neighbours) with named reasons; verify pytest for each block and a neutral shot that passes
- [x] 4.4 Insert shot creation and paid re-seed/re-roll through quotes; verify pytest: insert shot placed after with covered range, re-seed from 1.9 s creates a frame keyframe and a pair quote

## 5. Region edit

- [x] 5.1 Model `region_edit` flags, `video_region_edit` step, availability reason, region edit quote and job producing a derived take with mask, range and instruction in lineage; verify pytest with a mock model supporting time ranges and one that does not (disabled with reason)

## 6. Music and voice

- [x] 6.1 Voices: design candidates, keep reference, versions; lines seeded from breakdown Said with speaker detection; line generation by clone from the reference; verify pytest with the mock provider for design → keep → line using the reference and recording the voice version
- [x] 6.2 Music cues from the music card cue sheet with seconds from planned shots and bpm from the beat grid; generation and placement hints on every clip; verify pytest: cue spanning scenes 3–4 has the summed length, line for 12B has placement beat 12B offset 0, local template quote shows zero cost and GPU time

## 7. Blender blocking

- [x] 7.1 `blocking.script` job with the brief and schema (fake adapter in tests), AST allowlist, script versions and revise-with-note; verify pytest: forbidden `socket` import refused naming it, revision stores version 2 and keeps 1
- [x] 7.2 `blender-sandbox` service (bubblewrap, no network, limits, timeout) and worker client; render attached as a composition reference; verify pytest with a fake sandbox for attach and timeout, and an integration test (skipped unless the sandbox is running) that a script opening a socket fails and a valid script renders a still

## 8. Hosted vendor

- [x] 8.1 Confirm the vendor's price and queue API from its docs and record the endpoints in `docs/providers.md`; verify the doc lists price, submit, status and cancel endpoints with links
- [x] 8.2 Vendor provider with BYOK account, curated models, live-price estimate cached ≤1 h in `vendor_prices`, queue submit/status/cancel; verify pytest against recorded HTTP fixtures: models unavailable without key, quote shows unit price and fetched time, price fetch failure gives no quote

## 9. Web screens

- [x] 9.1 Takes tab: animate with quote, side-by-side player with linked controls, selects editor, choose; verify Playwright with mock clips: animate a pair, set two ranges, render selects, choose, storyboard shows the chosen take and "3 takes"
- [x] 9.2 Batch edit bar and before/after; salvage drawer with block reasons; region edit tool; verify Playwright: batch edit two keyframes, retrim a take via salvage, see flip blocked on a shot marked with text
- [x] 9.3 Sound pages (voices, lines, music cues) and Blocking panel; verify Playwright with mocks: design and keep a voice, generate one line and play it, run blocking with the fake sandbox and see the render in references

## Workflow follow-up

- Archive the change after verification.

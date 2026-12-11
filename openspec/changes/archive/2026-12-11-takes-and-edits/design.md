# Design

## Context

generation-core provides the provider contract (operations are open strings), `provider_accounts`,
`model_settings` with steps, quotes (stored request, accept runs it), `generation_runs`, `keyframes`
with lineage, `shot_references`, preset chips, the job monitor and the `output_completed` hook.
people-and-roles gives `projects.view`, `content.edit` and `generation.run`; projects-and-board gives
`activity.record`. preproduction-and-references
provides `shots` (pair type, keyframe origin, screen direction, `has_text`, `chosen_take_id` slot),
held `character_locks`, the breakdown's Said fields, the music card's cue sheet and the beat grid.
This change adds video, edits, audio and blocking on top without a second quote or lineage path.

## Goals / Non-Goals

**Goals:** every derived output (selects, salvage, edit, region edit) is a new row linked to its
source, so nothing is overwritten and "re-rolls per approved shot" can be counted; free fixes never
touch a provider.

**Non-Goals:** take approval and rejection reasons (review-and-approval); timeline placement and
loudness (edit-and-delivery); upscaling; multi-vendor price comparison.

## Decisions

### Takes and pairs
- `take_pairs`: `id, company_id, project_id, shot_id, keyframe_id, pair_type, tier, quote_id, state,
  created_by, created_at`.
- `takes`: `id, company_id, project_id, shot_id, pair_id null, slot (A|B) null, n, tier, relation
  (pair|selects|retrim|punch_in|flip|reseed|reroll|region_edit), parent_take_id null, keyframe_id,
  media_id, duration_s, fps, width, height, motion_prompt_typed, motion_prompt_sent, prompt_parts,
  chips, references, model_id, provider_id, seed, settings, quote_id, run_id, licence_ack,
  prompt_version_id null, ops jsonb (retrim range, crop, flip, frame time, region), state,
  needs_look, created_by, created_at`.
- `take_selects`: `pair_id, idx, take_id, in_s, out_s`. "Use selects" renders them (ffmpeg concat
  with hard cuts, render pool) into a take with relation `selects` whose `ops` keeps the source ranges,
  so review and the timeline always deal with one take while the ranges stay editable upstream.
- `shots.chosen_take_id` gets its FK; choosing also stores `shots.saved_by` (relation chain of the
  chosen take) and `shots.reroll_count` (pairs created by re-roll before it) for learning-loop.
- A pair is one quote with two items and two `gen.take` jobs (seeds `s` and `s+1` unless given).
- `can_animate(keyframe)` in `studio/takes/policy.py` is a list of checks run by the pair quote
  endpoint before quoting or enqueueing; this change registers "is the shot's chosen keyframe".
  review-and-approval adds `review.gates.require_open("animate", keyframe)` to the list, whose
  `GateBlocked` becomes 409 `gate_blocked` naming the approver.
- Every stored take and audio clip fires generation-core's `output_completed(kind, id)` hook
  (review-and-approval runs its automatic checks from it). `takes.relation` is a text enum that later
  changes extend (edit-and-delivery adds `upscale`); `takes.keyframe_id` is how review finds the takes
  made from a rejected keyframe.
- Last frame: job `render.last_frame` (ffmpeg `-sseof`) makes a keyframe with relation `last_frame`
  and new column `keyframes.source_take_id`; frame grabs for re-seed use the same job with a time.
- Side by side: two `<video>` elements driven by one controller in the web client (shared
  `currentTime` on scrub, play/pause together); the full compare viewer is review-and-approval's.

### Batch edit
- `batch_edits`: `id, company_id, project_id, instruction, model_id, quote_id, item_count,
  created_by`; `keyframes.batch_edit_id` column added. Each item is a keyframe with relation `edit`
  and parent the original, one `gen.edit` job each, operation `image.edit`.
- Prompt sent: `Change only: {instruction}. Keep everything else exactly as in the source image:
  people, faces, outfits, framing and light.` (house lesson: edit a near miss rather than re-render).
- Retry of one failed item quotes that item alone.

### Salvage
- Ladder: if an installed pack has an entry of `kind: salvage_ladder` (ordered `steps: [{op, why}]`
  with `sources`), use it, else the built-in order. Read with the same minimal loader as preset chips
  until learning-loop's loader takes over; that loader must accept the `salvage_ladder` kind.
- Free ops run as `render.salvage` jobs with ffmpeg: retrim (`-ss/-to`, re-encode for frame accuracy),
  punch-in (`crop`+`scale` back to source size; warn when the crop's source pixels fall below the
  project's delivery height, default 1080), flip (`hflip`). No quote, no provider, recorded as
  `generation_runs` with provider `local-ffmpeg` and cost 0 so traces stay complete.
- Flip blocks (in `studio/takes/continuity.py`): `shots.has_text`; any held lock of a character in
  the shot with `one_sided_features` (new column on `character_locks`, set when a lock version is
  created; e.g. "scar on left cheek"); screen direction: if this shot is ltr/rtl and either active
  neighbour in film order within the scene has the same direction, flipping breaks it. Neutral shots
  pass. The response names the rule and the neighbours.
- Insert: creates a shot `{code}-ins{n}` after the shot (`shots.insert_for_take_id`,
  `shots.insert_range`), action from the person's text, pair type take whole, then the normal
  keyframe and take path.
- Re-seed: frame grab → keyframe (`last_frame` relation with time) → pair quote; re-roll: pair quote
  from the same keyframe with new seeds.

### Region edit
- `ModelSpec.region_edit = {mask: bool, time_range: bool, max_range_s}`; new step
  `video_region_edit` in model settings. The tool is enabled from the resolved model's flags.
- The web draws a brush mask on a frame (canvas → PNG uploaded as media) and a range on the scrub bar;
  operation `video.region_edit` with source video, mask, t0, t1, instruction. Output take relation
  `region_edit`, `ops.region` in lineage.

### Music and voice
- `voices`: `id, company_id, project_id, character_asset_id, n, description, model_id,
  reference_media_id, candidates jsonb, state, created_by` (versioned; a new description makes n+1).
- `voice_lines`: `id, company_id, project_id, character_asset_id, beat_element_id, scene_key,
  beat_key, text, direction, position`, seeded from breakdown beats' Said with speaker detection
  (`NAME:` prefixes, else the beat's single character, else unassigned for the maker to set).
- `audio_clips`: `id, company_id, project_id, kind (voice|music), voice_id null, line_id null,
  cue_key null, media_id, duration_s, placement jsonb {scene_key, beat_key, shot_id, offset_s},
  prompt_sent, model_id, provider_id, seed, settings, quote_id, run_id, parent_clip_id, chosen,
  state`. edit-and-delivery places clips from `placement`.
- Operations: `audio.voice_design` (description → candidates), `audio.voice_clone` (reference audio +
  text + direction), `audio.music` (style prompt, seconds, bpm). Cue seconds = sum of planned shot
  seconds over the cue's scenes; bpm from the beat grid when set. Local models run as ComfyUI audio
  templates; job kind `gen.audio`.

### Blender blocking
- `blocking_runs`: `id, company_id, project_id, shot_id, n, script, parent_run_id, note, state, error,
  output_media_ids, render_kind (still|animatic), limits jsonb, created_by`.
- `blocking.script` (llm pool) asks the gateway for `{script, notes}` with a brief: metres, Z up,
  capsule mannequins named per character, boxes for props, camera focal length from the shot's lens,
  move as keyframes over the shot's seconds at 24 fps, EEVEE at 960×540 into `/out`.
- Static check before running: Python AST; imports limited to `bpy`, `mathutils`, `math`, `random`;
  no `__import__`, `exec`, `eval`, `compile`, `open`. Defence in depth only.
- Sandbox: a separate compose service `blender-sandbox` (image `studio-blender`, Blender LTS) on an
  internal network reachable only by the render worker, no internet egress. It runs each script with
  bubblewrap (new namespaces, no network, read-only root, tmpfs `/tmp`, bind `/out`), `--factory-startup
  --disable-autoexec -b --python`, `prlimit` CPU 120 s, 2 GB memory, 256 processes, wall timeout 180 s,
  then encodes an animatic with ffmpeg. The worker never mounts the Docker socket. The output is
  attached as a shot reference (`source_kind = upload`, role composition) linked to the run.
- *Alternative:* run Blender in the worker container. Rejected: an LLM-written script would share the
  worker's credentials and network.

### Hosted vendor
- First vendor: fal.ai (broad image, edit and image-to-video catalogue, queue API, per-endpoint price
  API). Provider `fal`: models from a curated `fal_models.yaml` (endpoint id, kind, operations,
  max refs, price unit); `estimate()` reads the vendor price API, cached in `vendor_prices`
  (`company_id, provider_id, model_id, unit, unit_price, currency, fetched_at`) for at most one hour;
  no price → estimate raises "price unavailable" and no quote is made. `generate()` submits to the
  queue, `status()` polls it and downloads result URLs, `cancel()` cancels the queued request.
- Task 11.1 confirms the price endpoint against the vendor's docs before building; if it is missing,
  the vendor is swapped for one that publishes prices (the spec does not change).

### Endpoints (all under `/api`)
| Method, path | Permission |
|---|---|
| POST `/shots/{id}/pairs/quote` (keyframe_id, tier) | `generation.run` |
| GET `/shots/{id}/takes`; GET `/takes/{id}` (lineage, earlier, later) | `projects.view` (+ `shares.visible`) |
| PUT `/pairs/{id}/selects`; POST `/pairs/{id}/selects/render` | `takes.edit` |
| POST `/shots/{id}/takes/{tid}/choose` | `takes.choose` |
| POST `/takes/{id}/last-frame` (to next shot); POST `/takes/{id}/frame` (t) | `takes.edit` |
| GET `/takes/{id}/salvage` (ladder with costs and blocks) | `projects.view` |
| POST `/takes/{id}/salvage/{op}` (retrim, punch_in, flip, insert) | `takes.edit` |
| POST `/takes/{id}/salvage/reseed/quote`, `/salvage/reroll/quote` | `generation.run` |
| POST `/batch-edits/quote` (keyframe ids, instruction); GET `/batch-edits/{id}` | `generation.run` / `projects.view` |
| POST `/takes/{id}/region-edit/quote` (mask media id, t0, t1, instruction) | `generation.run` |
| GET, POST `/projects/{pid}/voices`; POST `/voices/{id}/design/quote`; POST `/voices/{id}/keep` | `projects.view` / `audio.edit` / `generation.run` / `audio.edit` |
| GET, POST `/projects/{pid}/voice-lines` (+ `/seed`); PATCH `/voice-lines/{id}`; POST `/voice-lines/{id}/generate/quote` | `projects.view` / `audio.edit` / `generation.run` |
| GET `/projects/{pid}/music-cues` (from cue sheet); POST `/music-cues/{key}/generate/quote` | `projects.view` / `generation.run` |
| GET `/projects/{pid}/audio-clips`; POST `/audio-clips/{id}/choose` | `projects.view` / `audio.edit` |
| POST `/shots/{id}/blocking` (note, parent_run_id); PUT `/blocking-runs/{id}/script`; POST `/blocking-runs/{id}/run`; GET `/blocking-runs/{id}` | `generation.run` / `projects.view` |
Accepting any of these quotes is generation-core's `POST /quotes/{id}/accept` with its rules. Every
mutating route calls `activity.record`; item types `take`, `audio_clip`, `voice` and `blocking_run`
are registered.

New permission keys and default grants: `takes.edit` (owner, producer, director, editor, artist),
`takes.choose` (owner, producer, director), `audio.edit` (owner, producer, director, editor).

### Screens
- **Shot workspace → Takes**: Animate (pair quote), pair player side by side with linked controls,
  selects ranges on each scrub bar, keep whole A/B, choose; takes strip with relation badges; lineage
  panel; Salvage drawer (ladder, cost, block reasons, source of the order); Region edit tool (mask
  brush, range, instruction, disabled with reason when unsupported).
- **Keyframe strip**: multi-select → batch edit bar (instruction, quote); before/after slider on each
  edit.
- **Project → Sound**: Voices (per character: description, candidates, keep), Lines (seeded from the
  breakdown, edit text and direction, generate, play), Music cues (from the cue sheet, generate,
  play, choose).
- **Shot workspace → Blocking**: script view and edit, revise with a note, run, render preview, shown
  attached in References.

## Risks / Trade-offs

- [Selects rendered into a take lose frames at cut points] → re-encode at source fps with exact
  frame boundaries; ranges stay editable and re-renderable.
- [Punch-in degrades quality] → warning against delivery height; original kept.
- [Sandbox escape from an LLM-written script] → no Docker socket, separate service, bubblewrap with
  no network, resource limits, AST check, scripts stored for audit; a test asserts a script opening a
  socket fails inside the sandbox.
- [Vendor price API changes or is down] → no quote means no paid run; error shown; cached price ≤1 h.
- [Speaker detection from Said is wrong] → lines are proposals the maker edits before generating.
- [Native model audio in video takes] → house lesson: not acceptable; video takes are generated and
  stored without relying on their audio track, and the timeline uses `audio_clips`.

## Migration Plan

One Alembic migration adds the tables with RLS, the FK on `shots.chosen_take_id`, columns
`keyframes.source_take_id`, `keyframes.batch_edit_id`, `shots.insert_for_take_id`, `shots.insert_range`,
`shots.saved_by`, `shots.reroll_count`, `character_locks.one_sided_features`, and the
`video_region_edit` step value. Compose gains `blender-sandbox`. Rollback: downgrade and remove the
service.

## Implementation notes

Recorded by session te1 (groups 1, 4, 7 and 8.1), 2026-12-10.

- **Pack kind `salvage_ladder` (small schema addition).** `studio/packs/schema.py` (learning-loop's pack
  format) gains `salvage_ladder` in `KINDS`, `SalvageStep {op, why}` with `op` in retrim, punch_in,
  flip, insert, reseed, reroll, and `SalvageLadder` (steps, at least one, no op twice). Nothing else in
  the format changed. Ops a ladder leaves out keep the built-in order after the listed ones. When more
  than one installed pack has a ladder, the first valid one is used and the menu says so; an invalid one
  is skipped with a warning naming it.
- **Module layout.** Salvage and blocking live in `studio/takes/` (`ops.py`, `ladder.py`,
  `continuity.py`, `salvage.py`, `allowlist.py`, `sandbox.py`, `blocking.py`, `routes.py`), not a
  separate `studio.blocking` package.
- **Retrim cuts by frame, not `-ss/-to`.** Times are snapped to the source's frames and cut with
  `trim=start_frame:end_frame` (re-encoded, audio dropped), so the result is frame-exact and `ops` records
  both the requested seconds and the frames used.
- **Derived takes.** A salvage take copies its source's lineage (keyframe, prompts, chips, references,
  seed, settings) so the trace stays complete, with `relation` = the op and `parent_take_id` = the
  source. `takes` also has `warnings` (for example punch-in below delivery height) and `error`.
- **Columns on other changes' tables** (`character_locks.one_sided_features` and the new `shots`
  columns) are read with SQL, because those tables' ORM classes belong to other changes.
- **`blocking_runs`** has, beyond the listed columns: `notes` (the model's), `origin` (model | you),
  `problems` (the allowlist's findings), `reference_id` (the composition reference the render became,
  instead of a new column on `shot_references`), `job_id`, `model_call_id` and `finished_at`. States:
  drafting, scripted, refused, rendering, rendered, failed.
- **Hand edits.** `PUT /blocking-runs/{id}/script` stores a new version (origin you, parent the edited
  run) and checks it at once; it renders only on `POST /blocking-runs/{id}/run`. The render job checks
  the script again before it calls the sandbox. Added `GET /shots/{id}/blocking` (list, projects.view).
- **Allowlist (deny by default).** Beyond the listed rules: only a whitelist of AST node types (no
  classes, async, generators, global, match, decorators); no attribute or name starting with `_`; no
  dunder strings; every name read must be bound in the script or be a safe builtin (`getattr`, `type`,
  `object`, `vars`, `globals` and the like are not); `bpy` attributes that reach files, scripts, add-ons,
  handlers, drivers or the window manager (`wm`, `utils`, `app.handlers`, `texts`, `preferences`,
  import/export and save/open operators and others) are refused; scripts over 64 KB are refused.
- **Sandbox: Docker-native, no bubblewrap (decision 2026-12-10).** The first build (bubblewrap behind an
  HTTP server) was blocked by the dev box's AppArmor and needed seccomp and AppArmor unconfined. Per the
  user's decision it was replaced, with no host changes, by `apps/blender-sandbox` (image; Blender 4.5.17
  pinned by SHA-256; default user non-root) and a `blender-sandbox` service in `deploy/compose.yaml`:
  `network_mode: none`, read-only root, tmpfs `/tmp` and `/work`, `cap_drop: ALL` plus only SETUID,
  SETGID and KILL, no-new-privileges, `pids_limit`, `mem_limit`, `cpus`, `init: true`. Docker's default
  seccomp and AppArmor profiles stay on. No HTTP or socket: the worker and the service share a jobs
  volume (worker writes `jobs/<id>/script.py`, then `job.json`; the runner writes `out/`, then
  `result.json`; the worker polls with a timeout). Per job, the runner repeats the AST allowlist (the
  API's `allowlist.py` is copied into the image), then runs `jobwrap.py` under `setpriv` as uid 20001
  (no groups, all capability sets cleared, no_new_privs). jobwrap makes a fresh `/work/job` (0700) and
  runs Blender under `prlimit`: 4 GiB address space, since EEVEE under Mesa fails at 2 GiB; 120 CPU s;
  128 processes; 256 MiB files. A wall clock of 180 s kills the process group, and the runner then
  kills and reaps every process of uid 20001. The runner is root with no DAC override and reaches the
  volume through group 10200, so a script can read neither other jobs nor the service. The script uid
  is 20001, not the design's 10001, because the API image's worker already uses 10001. The design's
  "internal network" became no network at all. The HTTP token went with the HTTP server. Prod notes:
  `docs/blender-sandbox.md`.
- **Live-test findings.** (1) EEVEE needs about 4 GiB of address space, so the per-job limit is 4 GiB
  and the container 6 GiB, letting prlimit trip before the out-of-memory killer. (2) Killed jobs leave
  orphans re-parented to PID 1. Without an init they stay as zombies that count against the jail uid's
  process limit, so the runner reaps them, and compose also sets `init: true`.
- **Insert, re-seed and re-roll (4.4): routes and bodies (align `SalvageDrawer.tsx`).**
  - `POST /takes/{id}/salvage/insert {in_s, out_s, action}` (takes.edit) → 201
    `{shot: ShotOut, take_id, insert_range: {take_id, in_s, out_s, seconds}}`. It makes shot `{code}-ins{n}`
    right after the shot in its scene, moving later shots down. The shot's seconds are the covered range
    (0.2–10 s). It has no keyframe and is take-whole, so it goes through the normal keyframe and take path,
    each quoted then. It sets `shots.insert_for_take_id` and `insert_range`. The take must be ready and the
    range inside it.
  - Re-seed is two calls on `POST /takes/{id}/salvage/reseed/quote` (generation.run), not one. With `{t}`
    it returns 202 `{keyframe, job_id, quote: null, started: false}`: the frame at t becomes a keyframe of
    the same shot through the existing free frame job (`last_frame` relation, `source_take_id`). Poll the
    keyframe until it is ready. With `{keyframe_id, tier?, model_id?, seed?, prompt?, chips?, via?}` it
    returns 201 `{quote, pair, started, keyframe}`, a pair quote with relation `reseed` from that frame,
    which runs after a yes. Two steps keep ffmpeg out of the request, and let the review gate's
    keyframe-before-animate (when on) refuse with `gate_blocked` until the frame is approved, without
    losing the frame. A keyframe that is not this take's frame gets `not_this_take`; one still being
    taken gets `keyframe_not_ready`.
  - `POST /takes/{id}/salvage/reroll/quote {tier?, model_id?, seed?, prompt?, chips?, via?}`
    (generation.run) → 201 `{quote, pair, started, keyframe}`, a pair quote with relation `reroll` from the
    keyframe the take was animated from. When no seed is given, the new seeds avoid the take's. The
    chosen-keyframe and gate checks apply as for any pair. Choosing a re-roll take counts it in
    `shots.reroll_count`.
- **Vendor (8.1).** fal.ai publishes both APIs (price: `GET https://api.fal.ai/v1/models/pricing`;
  queue: submit, status, result, cancel on `queue.fal.run`), so the vendor stays fal.ai. There is no
  separate cost-estimate endpoint; the estimate is unit price × units. Details in `docs/providers.md`.
- **Video region edit step.** `video_region_edit` was already in 0006_1's `model_settings` step check,
  so 0007_1 does not touch it.

Recorded by session te2 (groups 2, 3, 5, 6 and 8.2), 2026-12-11.

- **Paid runs are `gen.run` jobs told apart by target kind.** The design's `gen.take`, `gen.edit`,
  `gen.region_edit` and `gen.audio` are generation-core `gen.run` jobs whose run target is `take`,
  `keyframe` or `audio_clip`. Only `gen.run` jobs are re-quoted by the job monitor's retry, so this keeps
  every paid run under the quote rules. Takes and audio clips register `runner.TARGET_HOOKS` and
  `quotes.ACCEPT_HOOKS` (purposes `take_pair`, `take_region_edit`, `batch_edit`, `voice_design`,
  `voice_line`, `music_cue`); failures are read back from the job (`sync_states`), as keyframes do.
- **`can_animate` is a registry** (`studio/takes/policy.py`): named checks run in order, the first
  refusal wins, and `refusals()` collects every reason for `GET /shots/{id}/animate`. Review's gate is
  check `review_gate` (order 10, `gates.require_open(..., "takes.animate", "keyframe", id)`), before the
  chosen-keyframe rule (order 50), so review's registry walk (an unchosen, unapproved keyframe) gets 409
  `gate_blocked`. The gated action is registered as `POST /api/keyframes/{subject_id}/pairs/quote`, an
  alias of `POST /shots/{id}/pairs/quote` addressed by the keyframe (body optional). Other changes add
  checks with `policy.register(name, fn, order)`.
- **Pair type.** The shot's `pair_type` (`cut_inside` / `take_whole`) is stored on the pair as
  `selects` / `take_whole`; selects on a take-whole pair are refused (`take_whole_pair`).
- **Choosing a take** sets `shots.chosen_take_id`; `saved_by` is the chain of relations from the chosen
  take back to its pair (for example `["selects"]`, `["flip", "reroll"]`), `reroll_count` the number of
  reroll pairs made up to the chosen take. Only ready takes can be chosen.
- **Last frame.** `POST /takes/{id}/last-frame` takes the shot's chosen take only (409
  `not_chosen_take`) and defaults to the next shot in film order. It makes a keyframe (relation
  `last_frame`, provider `local-ffmpeg`, `source_take_id`) through a `render.last_frame` job written as
  a zero-cost run without a quote. When the target shot's `keyframe_origin` is `previous_last_frame` and
  it has no chosen keyframe, the new keyframe is chosen for it. `POST /takes/{id}/frame {t}` makes a
  keyframe of the same shot from any time and chooses nothing.
- **Selects render** cuts by frames (the same rule as retrim), scales every range to the first take's
  size and fps and concatenates; the new take (relation `selects`, same pair, no slot) records the
  ranges, slots and frames used. Source takes are never written.
- **Takes are review subjects** (kind `take`, `studio/takes/subjects.py`): loader, visibility (the
  shot's shares), project list, takes made from a keyframe or derived from a take, and the previous
  take.
- **Batch edit** writes each edit through generation-core's keyframe hook (relation `edit`, parent the
  original) and then sets `keyframes.batch_edit_id`. A single-item retry re-runs the same edit row
  (`retry_of` the failed run). The batch view keeps the selection order from the quote.
- **Region edit (small generation-core change).** `ModelSpec` gains `region_edit: {mask, time_range,
  max_range_s} | None`; the mock provider adds `mock:video-region` (operation `video.region_edit`, mask
  and time range, 5 s at most). The source clip is reference role `source_video`, the mask is the
  request's `mask`, and `t0`/`t1` go in the request params. Availability is read from the project's
  `video_region_edit` model; with no capable model anywhere the reason is "No model here can edit part
  of a clip."; with a capable model elsewhere the reason names it.
- **Endpoints added** beyond the list: `GET /shots/{id}/animate`, `GET /pairs/{id}`,
  `GET /takes/{id}/region-edit` (availability), `POST /batch-edits/{id}/retry/quote`.
- **Music and voice (small generation-core change).** The `voice` step also accepts
  `audio.voice_design` and `audio.voice_clone`; the mock `mock:audio` offers both (one reference). A voice
  design is one run with `count` candidates (three by default); `POST /voices/{id}/keep` takes one
  candidate's media and supersedes the character's older kept version. Lines are cloned from the newest
  kept voice (reference role `voice`, direction in params), and each clip's `settings` records
  `voice_id`, `voice_version` and the reference. Speaker detection: `NAME:` prefix, else the beat's single
  character, else the scene's single character, else none (the maker sets it); a leading `(…)` becomes the
  direction. Seeding again adds only beats without a line.
- **Music cues** are read from the approved music card version (`data.card.cues`, prompts from
  `data.prompts` by cue). A cue's key is its label slugged; its scenes may be scene keys, scene ranges
  (`3–4`), beat keys or beat ranges (`1A-1C`). Length = planned shot seconds over those scenes or beats,
  or the breakdown's beat seconds where no shot is planned yet. Tempo = the beat grid track's when set,
  else a number in the cue's tempo. The route is `POST /projects/{pid}/music-cues/{key}/generate/quote`
  (cue keys are per project). Music clips' placement also lists `scene_keys`.
- **Clients** see only voices and audio clips shared with them, and no lines or cues. Line activity is
  recorded under item type `voice` with the line id in its data.
- **Open (generation-core): company ComfyUI templates cannot be quoted.** `quotes.estimate` finds models
  with `registry.find_model`, which knows built-in models only, so a company template (for example a
  local voice-clone workflow) is refused with `unknown_model` though the catalogue lists it. There is no
  built-in voice template, so 6.2's local-template quote is verified with the built-in ACE-Step music
  template (zero cost, template GPU seconds, lineage names the template). Fix belongs in generation-core
  (look up company models through `catalog.find`).
- **Hosted vendor (8.2).** Provider `fal` in `studio/generation/providers/fal/` (curated
  `fal_models.yaml`; registered in generation-core's `BUILTINS`, one line). Generation-core's catalogue
  now uses a provider's `account_hint` for the "not configured" reason, so fal's models say "add your
  key". The quote item's `basis` and `price_source` carry the unit price and fetch time (no new quote
  field). The price is held per workspace in `vendor_prices` for at most an hour; with none held and the
  price call failing, `estimate()` raises and quotes refuse with `estimate_failed` ("could not be
  fetched; no quote is given"). Non-USD prices and unknown price units also refuse. A run is charged at the
  price held when it was submitted; fal's own error text is kept on a failed run (not charged).
- **Egress for the vendor.** Agent-security's `safe_fetch.fetch(url, profile)` (its 4.1) is not built
  yet; its design maps provider calls to the `provider-api` profile "via generation-core's netguard".
  The fal client follows that: a fixed host list per purpose (`api.fal.ai`; `queue.fal.run`, which also
  covers the status, result and cancel URLs fal returns; `fal.media`, `*.fal.media` and
  `storage.googleapis.com/falserverless/` for files), https only, every URL vetted by `netguard` and called
  on the pinned address, redirects off, proxies ignored, downloads capped at 300 MB. Once 4.1 lands, the
  client should move onto `safe_fetch.fetch(url, "provider-api")`.
- **What a client sees of a take.** As for keyframes, a guest (client) sees a shared shot's takes, pairs
  and lineage page without the team's working material: model, provider, seed, ops, warnings, error,
  needs-a-look reasons, quote and run ids, and the lineage's prompts, chips, references, settings and
  licence acknowledgement are blanked (security review). Earlier and later takes of shots not shared with
  them are left out.
- **Vendor requests carry only priced inputs.** The fal provider sends only the inputs `fal_models.yaml`
  maps (prompt, seed, count, size, seconds, image); nothing in `GenRequest.params` passes through, so no
  field the estimate did not price can change what fal bills (security review).
- **Polls never overwrite a stored take or clip (raweb).** `video.sync_states` (GET shot takes) and
  `sound.sync_clips` ran on read paths and assigned `state = 'running'` unconditionally, so a poll that read
  the job as running while the worker's `ready` was uncommitted wrote `running` over it once the row lock
  freed. Both now use `video.guarded_sync`, the same scheme as generation-core's keyframes (d62162d):
  conditional UPDATEs (`... and state in ('queued', 'running')`), and a succeeded job whose row is still
  open is healed to `ready` from the run's stored output (a healed take gets its clip's length, rate and
  size and refreshes its pair). Tests stage the interleaving with a worker transaction holding the lock.
- **The worker registers takes as review subjects (raweb).** Kind `take` was registered only by the API's
  `takes.api.init`, so in the worker `subjects.kind_of('take')` was None and no take check was queued.
  `video.register()`, which runs when the job registry imports `studio.takes.video`, now registers it too.
- **Review label of a take** is "<shot code> · <take label>" ("12B · Take 1A"), the take label being the
  same `video.take_label` the takes API shows.
- **Web screens (teweb).** The shot workspace gets three views: Keyframes (the existing workspace),
  Takes (`/p/{pid}/shots/{sid}/takes`) and Blocking (`.../blocking`); Sound is a project page (`/p/{pid}/sound`)
  linked from the project rail after Storyboard. Components live in `apps/web/src/components/takes/`. Three
  small edits outside that folder carry them: `ShotWorkspace.tsx` shows the view tabs and the batch-edit panel
  (one picked keyframe is "edit instead of re-render"), `StoryboardPage.tsx` replaces the bare "take chosen"
  with a badge from `GET /projects/{pid}/takes/summary` ("Take 2 chosen · 3 takes"), and `ProjectShell.tsx`
  adds the Sound link.
- **The selects editor shows for a shot whose `pair_type` is `cut_inside`** (stored on the pair as
  `selects`); a `take_whole` shot offers "Keep take A/B whole" instead.
- **Salvage drawer rungs not yet backed by the API.** Task 4.4 (insert, paid re-seed and re-roll) is open, so
  the drawer calls the shapes it expects: `POST /takes/{id}/salvage/insert {in_s, out_s, action}` and
  `POST /takes/{id}/salvage/{reseed|reroll}/quote {via, t?}` returning `{quote, started}`. Until they land these
  rungs answer with the API's error; retrim, punch-in and flip are live. Align `SalvageDrawer.tsx` with 4.4.
- **Blocking renders straight after the script is written**; the panel's "Render vN" shows only for a version
  left `scripted` (a hand edit). A paid writing model's `cost_ceiling_required` estimate is shown in a confirm
  dialog and the draft re-sent with `max_cost_usd`.
- **Guests in the web.** Lineage, script, model, seed and saved-by details render only for project members
  with an edit or run permission; the sound clip and voice responses still carry model, prompt, seed and quote
  ids for a guest (reported to te2), which the web does not show.
- **What a client hears of sound (teweb).** A guest with a voice or clip shared sees the media and where it
  sits, never quote or lineage details: on clips the prompt, model, provider, seed, settings, quote, run
  and error are blanked; on voices the description sent to the model, the model, the job state and error,
  and each candidate's run and seed (candidates keep only media and number). The test checks each route's
  answer against a field allowlist.

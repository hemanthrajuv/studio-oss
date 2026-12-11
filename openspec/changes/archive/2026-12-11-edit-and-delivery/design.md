# Design

## Context

Foundations gives the render worker pool, media storage with signed URLs, jobs with SSE, RLS and
`require(permission)`. takes-and-edits produces video takes (two-take pairs with a kept range and marked cut
point) and voice/music assets; review-and-approval marks the approved take per shot and runs client review;
preproduction-and-references owns the shot list (order, planned length) and the beat grid; generation-core
owns providers, quotes and model licences. Screens: 07-edit (viewer, thumbnail track, VO and music tracks,
copilot "tighten 12C") and 08-delivery (masters, captions, loudness check, client review link). The mock
credits HyperFrames; the roadmap default is our own timeline JSON rendered with ffmpeg, HyperFrames later.

## Goals / Non-Goals

**Goals:** frame-exact timing with no drift; deterministic renders from a timeline version; one edit-ops
path for UI, copilot and MCP; renders and tests that need no model.

**Non-Goals:** realtime server-side preview streaming; an NLE feature set; HyperFrames embed.

## Decisions

### Timeline JSON (`studio.timeline/1`), integer frames
```json
{"schema": "studio.timeline/1", "fps": [24, 1], "width": 1920, "height": 1080,
 "mix": {"ducking": {"on": true, "depth_db": 9, "attack_ms": 150, "release_ms": 400}},
 "tracks": [
  {"id": "V1", "kind": "video", "clips": [
    {"id": "c1", "shot_id": "…", "source": {"type": "take", "take_id": "…", "version": 3},
     "src_in": 0, "src_out": 77, "at": 0, "gain_db": 0, "fade_in": 0, "fade_out": 0,
     "grade": {"lut_asset_id": null, "exposure": 0, "contrast": 1, "saturation": 1, "temperature": 0}}]},
  {"id": "A1", "kind": "voice", "clips": [{"id": "v1", "source": {"type": "asset", "asset_id": "…"},
     "src_in": 0, "src_out": 144, "at": 96, "gain_db": 0, "text": "We count them in, we count them out."}]},
  {"id": "A2", "kind": "music", "clips": []}, {"id": "A3", "kind": "effects", "clips": []}],
 "markers": []}
```
`at` is the absolute record frame (EDT-2 "absolute timecodes, so no drift"); `src_out` is exclusive. Source
media is conformed to the timeline fps by the proxy/render step, never by fractional arithmetic in the
document. *Alternative:* store OTIO as the native format. Rejected: OTIO uses rational times and a general
schema we would have to constrain anyway; we export to it instead. Keeping our schema also leaves a clean
mapping to a HyperFrames composition later.

### Edit operations
`POST /timelines/{id}/edits {base_version, ops[], note, via}` where `via` ∈ `editor|copilot|mcp`. Ops:
`trim{clip, src_in?, src_out?, ripple}`, `move{clip, at | before_clip}`, `split{clip, frame}`,
`delete{clip, ripple}`, `insert{track, source, src_in, src_out, at | before_clip}`, `swap_source{clip,
source}`, `set_gain{clip|track, db}`, `set_fade{clip, in, out}`, `set_grade{clip, grade}`,
`set_mix{ducking}`. Ops apply in order to a copy, the result is validated (no overlaps on a track, ranges
inside source length from `assets.duration_frames`), and saved as one version. The web editor keeps its own
undo stack and sends inverse ops (so undo is also a new version). Copilot tools map to this endpoint with
the editor's session (copilot-and-mcp's confirm-before-act applies).

### Tables (migration `edit_0001`; tenant tables with `company_id` + RLS)
| Table | Columns (beyond id, company_id, timestamps) |
|---|---|
| `timelines` | project_id, name (default "Main cut"), created_by; one main per project in this change |
| `timeline_versions` | timeline_id, version int, doc jsonb, based_on int, via, note, created_by; unique (timeline_id, version); never updated |
| `media_proxies` | asset_id, kind (`proxy540`,`thumbs`,`waveform`), asset_ref, fps, duration_frames |
| `renders` | timeline_version_id, purpose (`preview`,`master`,`delivery`), preset_key, settings jsonb, state, job_id, asset_id, duration_frames, lufs_i, true_peak_db, ffmpeg_cmd text, error |
| `delivery_presets` | key, name, settings jsonb, builtin=false (company presets; built-ins live in code) |
| `deliveries` | project_id, timeline_version_id, state (`rendering`,`ready`,`done`), done_by, done_at, override_reason |
| `delivery_outputs` | delivery_id, preset_key, reframe jsonb, render_id, client_review_deliverable_id |
| `delivery_check_items` | delivery_id, key, kind (`auto`,`manual`), state (`pass`,`fail`,`open`,`ticked`), detail jsonb, ticked_by |
| `clip_upscales` | take_id, take_version, timeline_clip_id, provider, model, factor, quote jsonb, accepted_by, job_id, result_take_version |

Needs-a-look is computed on read (`GET /timelines/{id}` compares each clip's source with the current approved
take for its shot and the asset's latest version) rather than stored, so it is never stale.

### Proxies and preview playback
On a take or audio asset being approved/added, `media.proxy` (render pool) makes a 540p H.264 all-intra-ish
proxy at the project fps (`-g 1` keyframes every frame is too large; use `-g 12`), thumbnails every second and
an audio waveform JSON. The browser plays the sequence with two alternating `<video>` elements pre-seeked to
the next clip, and Web Audio for audio tracks scheduled on the same clock. Accuracy target: within one frame
for audio sync; exactness comes from the server render. *Alternative:* render a preview file after every
edit. Rejected: seconds of latency per trim. *Alternative:* HyperFrames embed now. Deferred by roadmap.

### Render: ffmpeg filtergraph builder
`studio.edit.ffmpeg.build(doc, settings) -> argv` creates one `filter_complex`: per video clip `trim`/
`setpts`, `fps`, `scale`/`pad` or `crop` for reframe, grade (`lut3d`, `eq`, `colortemperature`), `concat` on V1
(gaps filled with `color=black`); per audio clip `atrim`, `adelay` to `at`, `volume`, `afade`, then `amix`
per track. Ducking is computed, not sidechained: volume automation on the music track from the voice clips'
frame ranges (`volume='if(between(t,…),…)':eval=frame` with linear ramps for attack/release), which is
deterministic and testable. Loudness: two-pass `loudnorm` (measure pass, then linear normalisation with the
measured values) to the preset's `I`/`TP`/`LRA`; a final `ebur128` measure writes `lufs_i` and `true_peak_db`.
Output is written to a temp file and stored as an asset only on success. `timeline.render` and
`delivery.render` run in the render pool; ffmpeg progress (`-progress pipe:1`) becomes job progress.
Tests generate sources with `lavfi` (`testsrc2`, `sine`) — real ffmpeg, no models.

### Assembly
`POST /projects/{id}/timeline/assemble {tolerance_frames}` → new version (fast, in-request; no model).
Inputs: shot list order and planned length, `take-review` approved take per shot, the pair's kept range and
cut point from `video-takes`, and `beat-grid` downbeats. Fresh timeline: place clips back to back from 0;
snap each cut to the nearest downbeat within tolerance if the sources allow, else keep and report
off-beat. Existing timeline: insert newly approved shots before the next clip in shot order with ripple on
V1; never touch other clips; changed approvals surface as needs-a-look. Result includes `missing` and
`off_beat` lists. Music from `music-and-voice` is placed on A2 at 0 when the project has a chosen track.

### Delivery
Built-in presets in `studio/delivery/presets.py`:
`youtube_1080` (1920×1080, H.264 High, 12 Mb/s, AAC 320k, -14 LUFS, -1 dBTP), `youtube_4k`,
`vertical_1080x1920` (-14 LUFS, max 180 s noted for Reels/Shorts), `square_1080`, `broadcast_master`
(ProRes 422 HQ, PCM 48 kHz, -23 LUFS, -1 dBTP, EBU R128), `review_proxy` (720p, 4 Mb/s, -16 LUFS). Company
presets override by key. Reframe: `crop` with `x_center` 0..1 (default 0.5, per output) or `pad`.
Checklist (data in `studio/delivery/checklist.py`): auto `loudness_ok`, `duration_ok`, `no_needs_a_look`,
`licences_ok` (asks `model-licences` for each clip's take lineage against the project's use, e.g. client
work), `captions_present` (only when the preset asks for captions); manual `music_rights_cleared`,
`credits_checked`, `client_approved` (team projects only; auto-passes when client-review shows approved).
Captions: SRT/VTT built from voice clips' `text` and frames; editable in the Delivery tab before export.
OTIO: `opentimelineio` builds a Timeline with one video and audio tracks, `RationalTime` at fps, external
references to `media/<asset_id>.<ext>`; the zip export (`delivery.render` sub-step) bundles media. A
round-trip test reads the file back and compares clips. Client review: `client-review` service creates a
deliverable for the output asset; we store its id and show its round count.

### Upscale
`POST /timelines/{id}/upscale/quote {clips[], factor, provider, model}` → per-clip quotes from the
provider's `estimate()` (cost-quotes); `POST …/upscale {quote_id, accept: true}` enqueues `edit.upscale` (gen
pool) per clip: render the clip's source range with its grade baked in (ffmpeg, render pool sub-job), call the
provider's upscale capability, store the result as a new take version with lineage (original version,
provider, model, factor, grade). The clip gets `alternates` and a `swap_source` op chooses it. Provider must
declare an `upscale` capability; the local ComfyUI workflow (generation-core) and the mock provider do.

### Endpoints (under `/api`) and permissions
| Method, path | Permission |
|---|---|
| GET `/projects/{id}/timeline`; GET `/timelines/{id}/versions`, `/versions/{n}`; GET `/timelines/{id}/renders`; GET `/renders/{id}` | project member |
| POST `/timelines/{id}/edits`; POST `/timelines/{id}/restore {version}`; POST `/projects/{id}/timeline/assemble`; POST `/timelines/{id}/renders {version, purpose}` | `timeline.edit` |
| POST `/timelines/{id}/upscale/quote`, `/upscale` | `timeline.edit` + `generation.run` (spends) |
| GET `/delivery-presets`; GET `/projects/{id}/deliveries`, `/deliveries/{id}` (outputs, checklist, download URLs) | project member |
| POST `/delivery-presets`, PATCH `/delivery-presets/{key}` | `delivery.presets` |
| POST `/projects/{id}/deliveries {version, outputs[]}`; POST `/deliveries/{id}/checks/{key}` (tick); POST `/deliveries/{id}/done {override_reason?}`; GET `/deliveries/{id}/captions.{srt,vtt}`, PUT captions; POST `/timelines/{id}/otio {version, with_media}` → job; POST `/delivery-outputs/{id}/client-review` | `delivery.manage` |

Role map additions: `timeline.edit` → owner, producer, director, editor; `delivery.manage` → owner, producer,
editor; `delivery.presets` → owner, producer. Each is registered in people-and-roles' `PERMISSIONS` table. The client-review button and
the client-approval checklist item appear only when the workspace's `workspace.team` flag is on, so solo
makers (owners of a workspace of one) never see them.

### Screens
- Edit tab `/p/[projectId]/edit` (07-edit): viewer with timecode `shot · HH:MM:SS:FF`; tracks (V1 thumbnails
  with shot and seconds, A1 voice, A2 music, A3 effects) with zoom; trim handles, drag reorder, split (S),
  delete, J/K/L, arrows for frames, undo/redo; inspector (source take link, in/out, gain, fades, grade,
  original/upscaled); toolbar: Assemble, Render preview, Upscale…, versions drawer; needs-a-look badge on
  clips; running length line.
- Delivery tab `/p/[projectId]/delivery` (08-delivery): version picker (defaults to latest), preset
  checkboxes with reframe control per non-16:9 preset, Render; outputs table (preset, state, LUFS/TP, size,
  download, Send for client review — team only); checklist with automatic results and manual ticks; captions
  editor and export; Export OTIO; "Mark delivered" (asks for a reason when items are open).
- Settings → Delivery presets (owner, producer).

## Risks / Trade-offs

- [ffmpeg licence: GPL builds pull in x264] → the image uses a distro ffmpeg; open-source-release records it
  in the notices; AGPL core is compatible with running GPL ffmpeg as a separate program.
- [Browser preview drift on long timelines] → clips are scheduled from the absolute `at`, not accumulated;
  a Playwright test plays across 5 clips and checks the reported frame at each boundary.
- [Large renders block the render pool] → preview renders use the proxy media at 540p; masters run with
  `nice` and one job per worker; pool size configurable.
- [Re-assembly surprises editors] → it only inserts and reports; nothing existing moves except the ripple
  after an inserted clip, shown in the version note.
- [Variable frame rate sources] → proxies and render inputs are conformed with `fps` filter; take duration in
  frames is computed from the conformed proxy.

## Migration Plan

New tables and job kinds only. ffmpeg is added to the api/worker image. Rollback drops the tables; take
versions created by upscale stay as ordinary takes.

## Open Questions

- Whether a project needs several named timelines (e.g. 30 s and 60 s cuts); the tables already allow it,
  the screens show one "Main cut" for now.

## Implementation notes

- Migration: the tasks' `edit_0001` is revision `0014_1` (change 14 in roadmap order), chained on `0011_1`.
  Besides the design's tables it widens `takes.relation` with `upscale` (an upscaled take is a new take with
  `parent_take_id` set, enforced by `takes_upscale_parent`). `timeline_versions` is append-only at the grant
  level (the app role has INSERT and SELECT only). `renders` carry `timeline_id`, `version`, `silent` and
  `clips` (each clip's source, for render lineage); `deliveries` carry `captions` (edited cues) and
  `open_items` (what was open when "deliver anyway" was used); `media_proxies` carry `data` (thumbnail
  sprite layout, waveform peaks); `clip_upscales` carry `state`, `error`, `quote_id` and `result_take_id`
  (a take row is a take version in takes-and-edits, so the result is a take id, not a number).
- ffmpeg: the API image installs Debian 13's ffmpeg (7.1) as a separate program; `STUDIO_FFMPEG` /
  `STUDIO_FFPROBE` (takes-and-edits) choose other binaries.
- Proxies are queued when a take is approved (review's `verdict_recorded`) and when a timeline save places a source that has none at the project's rate. There is no upload event to subscribe to (the media upload route belongs to another change), and an uploaded file only matters to the edit once it is placed, so "on upload" became "on placement". A proxy already made at that rate, or one queued, is not queued again.
- Preview renders read the 540p proxy of a take when it exists at the timeline's rate, else the original; masters always read originals. Preview output is the preset height (720) capped at the timeline's height.
- Loudness: the second `loudnorm` pass aims 0.5 dB under the preset's true-peak ceiling, because AAC encoding adds a little peak; the measured `ebur128` values of the final file are what the render records. Integrated loudness at or below -70 LUFS (or none) is recorded as silent.
- `timeline.render` runs once (`max_attempts=1`, failures are `no_retry`): the same inputs fail the same way. Track pad labels are numbered (`t0`, `a3`), never derived from track or clip ids, so no document text reaches a filter graph; filter-option file paths are limited to `[A-Za-z0-9_./-]` and anything else is refused, not escaped.
- Sound comes from the audio tracks only: a video clip's own audio stream (if a take has one) is not mixed. Mono sources are up-mixed to stereo with ffmpeg's default -3 dB pan law. Ducking is one `volume` expression on the music track (evaluated per frame): full level outside voice clips, `depth_db` down inside them, with linear attack before and release after each line.
- Guests (clients, outside reviewers) on timelines and renders (`studio.edit.guests`, from te1's review of adc001c): the timeline and its versions show a guest only clips of shots shared with them, each cut to an allowlist (id, shot, timing, source take), with no notes, author or needs-a-look. A render is a picture of every clip in it, so a guest sees a render only when every shot in it is shared with them, and then without the job, error, ffmpeg command, model, provider or settings beyond the output size.
- Assembly (`studio/edit/assembly.py`): `POST /projects/{id}/timeline/assemble {base_version?, tolerance_frames?}` (default tolerance 0.25 s in frames). An approved selects take is placed as one clip per kept range from the range's own take (ids `12C.A`, `12C.B`), so the director's A/B cut stays; the planned length caps the shot from its end. Only cuts between shots snap (the last clip's end and the A/B cut inside a shot do not); a cut moves by changing the out point of the clip before it, within its source. Music goes on A2 only when A2 is empty: the beat-grid song from its grid offset when the project has a grid (so beats line up), else the chosen music clips back to back, cut at the timeline's end. Re-assembly with nothing new saves no version (`changed: false`). Shots come from `film_order` (scene order, then position).
- Delivery (`studio/delivery/`): an output is a render with purpose `delivery` run by the `delivery.render` job (the same pipeline as `timeline.render`), its preset snapshot kept on `delivery_outputs.preset`. A delivery's state is worked out on read from its outputs (rendering, ready, failed); only `done` is stored. The checklist's automatic items are also worked out on read and are written to `delivery_check_items` as a snapshot when the delivery is marked delivered; manual items are rows as they are ticked. A preset's `captions: true` adds the captions item. Licence lineage of a clip: its take, parent takes, selects source takes and the take's keyframe, plus an audio clip's model. `PATCH /delivery-presets/{key}` on a built-in key makes the company's own copy. Guests get no delivery routes (404): delivered work reaches them through client review.
- Captions are user text: they only go into the SRT/VTT files (cleaned so they cannot add a cue: no blank lines, `-->` replaced), never into ffmpeg, and are not burnt in. A voice line split across adjacent clips of the same source is one caption.
- OTIO: `POST /timelines/{id}/otio` returns the `edit.otio` job; its result names the stored asset (`.otio`, or `.zip` with `media/<asset_id>.<ext>`). Studio's ids, gain and fades go in each clip's OTIO metadata.
- Client review: renders are registered as review subjects (kind `render`, already in review's kinds); sending an output uses `studio.review.clients`' own helpers (`_items`, `_open_round`, `_status`) so the deliverable, rounds and links behave exactly as client-review's, and sending again opens a new round on the same deliverable. A solo workspace gets 403 `team_only` and `team: false` on the delivery (the UI hides the button).
- Grade: LUTs are always copied into the render's temp dir as `lut<n>.cube` (found by 8.1's test): lut3d chooses its parser from the file extension, and the local store's own object path has none (and may hold characters the filter-option whitelist refuses).
- Upscale (`studio/edit/upscale.py`): the quote is made with `quotes.create(..., auto_run=False)` so even a free local quote waits for an explicit yes. Each clip's run references an input asset whose id is chosen at quote time; `edit.upscale_input` (render pool) renders the clip's source range with its grade baked in to that id, and accepting is refused (409 `input_not_ready`) until every input exists, so the provider never sees an ungraded or missing input. Accepting goes through `quotes.accept` (expiry, re-price, licence acknowledgements, budget); its refusals are returned, not raised, so a fresh quote commits and the upscale rows move to it. The result is written by a generation runner target hook (`clip_upscale`) as a new take of the same shot (`relation` `upscale`, `parent_take_id` the original, `n` the next number, `ops` with factor, range and the baked grade); the original take and the timeline are not touched. A failed run is shown on the upscale with the provider's words (read from the gen job). `POST /upscales/{id}/use` is the original/upscaled switch: a timeline save that swaps the source (the old one kept as an alternate), sets the range to the new take's 0..length and clears the grade (it is baked in); choosing the original restores the range and grade. Model choice is explicit in the request (`model_id` with the `video.upscale` operation) rather than a model-settings step, which would have meant editing generation-core's step list; the mock provider gained `mock:video-upscale` for tests (one model entry in `providers/mock.py`).
- `GET /timelines/{id}/media?version=n` (asked for by the web session for the Edit tab): per source of the version (and, for team members, clip alternates) signed URLs for the original and the 540p proxy at the timeline fps, the thumbnail sprite with its layout (rows and tile height are now recorded by the proxy job), waveform peaks and the source length in timeline frames. Guests get the sources of the clips their guest timeline shows. Only files of the same project are signed.
- Web (session lsweb, 6.1–6.3, 7.7, 8.3): undo and redo are `POST /timelines/{id}/restore` of the version the
  edit was made on, so each undo saves a newer version (the spec's "previous order saved as a newer version")
  rather than moving a pointer; the client keeps the undo/redo stacks for the page's life only. Trims from the
  handles and the inspector ripple on V1 and not on sound tracks. The sequence player swaps two `<video muted>`
  elements on V1 and plays A1–A3 as decoded Web Audio buffers; the Web Audio clock is the master, and a video
  more than two frames off it is re-seeked. It plays the 540p proxy from `GET /timelines/{id}/media` and falls
  back to the original when a source has no proxy; V1 clips show the media route's thumbnail sprite. For guests
  the timeline keeps a shot-less sound clip in place with its source reduced to `{type}`; the web shows it as a
  plain block. The Delivery tab shows loudness once an output's render is `ready` (a finished render's state),
  ticks manual checklist items at once and reverts on error, and treats a 403/404 on the deliveries list as
  "Delivery is for the production team". The Upscale dialog waits for every clip's `input_ready` before it
  enables the yes (the API answers `input_not_ready` before that) and cancels an open quote when closed; the
  inspector's Original/Upscaled switch is `POST /upscales/{id}/use` and goes on the undo stack like an edit.
- 9.1 (st-lsweb): "render master" is a `master` render from the Edit tab: the editor gained a Render master
  button beside Render preview (same job progress; the latest ready master is listed with its download and
  loudness), since the web had no way to start one. The Playwright flow (`e2e/edit-delivery.spec.ts`, 9.1) runs
  on the API's seeded demo cut (`e2e/fixtures/edit_demo.py`: six approved ffmpeg-made takes of "The Count" and a
  music bed; no model or paid provider is called): Assemble, trim 13A's tail by 12 frames (version 2), render the
  master of version 2, deliver version 2 to `youtube_1080` and `vertical_1080x1920`, export OTIO, and checks the
  OTIO's six clips with 13A ending at frame 70. The running length does not change on the trim: the music bed on
  A2 sets it.

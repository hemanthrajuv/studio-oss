# Tasks

## 1. Setup

- [x] 1.1 Add ffmpeg 7 to the api/worker Docker image and dev docs, `opentimelineio` to the API deps, and a pytest fixture that makes short `lavfi` test clips (`testsrc2`, `sine`) as assets; verify `ffmpeg -version` in the image and the fixture produces a 3-second 24 fps clip
- [x] 1.2 Migration `edit_0001` with the tables in design, `company_id` + RLS; add `timeline.edit`, `delivery.manage`, `delivery.presets` to the role map; verify upgrade/downgrade and the tenant-isolation and role-matrix tests cover the new tables and permissions

## 2. Timeline document and versions

- [x] 2.1 Pydantic schema `studio.timeline/1` with validation (no overlaps per track, `src_out > src_in`, ranges inside source `duration_frames`); verify pytest for each refusal in the timeline spec
- [x] 2.2 Timelines and versions routes (get, list versions, restore as new version, stale `base_version` → 409) and computed needs-a-look against approved takes and latest asset versions; verify pytest: restore v4 at v9 → v10; re-approval of 12C flags the clip and nothing is swapped; reviewer edit → 403; other company → 404
- [x] 2.3 Edit operations engine (trim, move, split, delete, insert, ripple delete, swap source, gain, fade, grade, mix) applied atomically to a copy; `POST /timelines/{id}/edits` with `via`; verify pytest per op including ripple trim moving later clips by exactly 12 frames and a batch refused whole when one op is invalid

## 3. Proxies and rendering

- [x] 3.1 `media.proxy` job (540p proxy at project fps, thumbnails, waveform JSON, `duration_frames`) triggered on approval/upload; verify pytest on a fixture clip: proxy exists, frame count matches
- [x] 3.2 ffmpeg filtergraph builder for video (trim, conform, scale/crop/pad, grade, concat with black gaps) and audio (atrim, adelay, volume, afade, amix); verify unit tests on argv for a 3-clip doc and a render test whose output duration equals the timeline length to the frame
- [x] 3.3 `timeline.render` job with ffmpeg progress → job events, temp file stored as asset only on success, `renders` row with settings and ffmpeg command; verify pytest: preview and master renders succeed, missing source fails naming the clip and stores nothing, render details list clip sources

## 4. Sound mix

- [x] 4.1 Gain and fades in the audio graph; verify a render test measures the music level falling to silence over a 2 s fade-out (ffmpeg `astats` per segment)
- [x] 4.2 Ducking as volume automation from voice clip ranges with attack/release; verify a render test: music ~9 dB lower (±1.5 dB) during a voice line than before it
- [x] 4.3 Two-pass `loudnorm` to preset targets and `ebur128` measurement stored on the render; silent timeline handled; verify render tests: output within 1 LU of -14 LUFS with TP ≤ -1 dBTP, silent timeline records "silent"

## 5. Assembly

- [x] 5.1 `POST /projects/{id}/timeline/assemble` for a fresh timeline: approved takes in shot-list order, planned length capped by take length, A/B pair split at the marked point, missing shots listed; verify pytest with seeded shots and takes
- [x] 5.2 Beat snapping within tolerance (whole frames, source permitting) and music placement; verify pytest: 120 bpm grid, cuts within tolerance land on downbeats, a cut needing frames beyond the source is reported off-beat
- [x] 5.3 Re-assembly on an edited timeline inserts new approvals with ripple and leaves trims untouched; verify pytest from the assembly spec's "new approvals after trimming" scenario

## 6. Browser editor

- [x] 6.1 Edit tab layout from 07-edit: viewer with timecode, V1 thumbnails, A1–A3 tracks, zoom, inspector for the selected clip, needs-a-look badges, running length; verify Playwright on the seeded demo: selecting 13A shows its source take and in/out
- [x] 6.2 Trim handles, drag reorder, split, delete, frame stepping, undo/redo sending edit ops; verify Playwright: drag 13A before 12B → new version, undo → previous order saved as a newer version
- [x] 6.3 Sequence preview player (two alternating video elements from proxies, Web Audio tracks on one clock); verify Playwright plays across 5 clips and the reported frame at each boundary is within one frame
- [x] 6.4 Copilot/MCP tool mapping for timeline edits (`via: copilot|mcp`) using the copilot's confirm-before-act; verify pytest that a copilot "tighten 12C" proposal applied through the endpoint creates a version labelled copilot and is reversible by restore

## 7. Delivery

- [x] 7.1 Built-in presets, company presets (`delivery.presets`), and `/delivery-presets` routes; verify pytest: built-ins listed, company preset visible only to its company, artist → 403 on create
- [x] 7.2 Deliveries: `delivery.render` per preset with reframe (crop x-center or pad) and loudness target, outputs tied to the timeline version, "newer cut exists" flag; verify pytest: three outputs from v12 with correct sizes and measured loudness; v13 leaves the delivery on v12
- [x] 7.3 Checklist: auto items (loudness, duration, needs-a-look, licences via model-licences, captions) and manual items, team-only client approval, "deliver anyway" with reason; verify pytest: research-only model on client work fails the licence item naming the clip; override records the reason; solo workspace has no client item
- [x] 7.4 Captions SRT/VTT from voice clips with edit before export; verify pytest that each line appears once with frame-exact times
- [x] 7.5 OTIO export job (optionally zipped with media by relative path); verify a round-trip pytest reads the file back with the same clips, order and frame ranges
- [x] 7.6 Send an output to client review (team projects) storing the deliverable id and showing its rounds; verify pytest with the client-review service and that a solo workspace gets 403/hidden button
- [x] 7.7 Delivery tab from 08-delivery (version picker, presets with reframe, outputs table with LUFS/TP and downloads, checklist, captions, OTIO, mark delivered); verify Playwright: deliver the demo cut to YouTube and vertical, tick manual items, mark delivered

## 8. Grade and upscale

- [x] 8.1 Per-clip grade (LUT asset or eq/temperature) in renders; verify a render test: graded clip's mean colour differs as expected and an ungraded neighbour is unchanged
- [x] 8.2 Upscale quote and accept endpoints, `edit.upscale` job baking the grade, calling the provider's upscale capability, storing a new take version with lineage; clip alternates and swap; verify pytest with the mock provider: no job without accept; success adds a take version and leaves the original; provider error is shown and the timeline is unchanged
- [x] 8.3 Upscale dialog in the Edit tab (selected clips, factor, provider, quote with GPU time or cost, confirm) and original/upscaled toggle in the inspector; verify Playwright with the mock provider

## 9. Integration

- [x] 9.1 End-to-end on the seeded demo: assemble → trim → render master → deliver two presets → export OTIO, with fake models and lavfi sources; verify one Playwright flow and `openspec validate edit-and-delivery --strict`

## Workflow follow-up

- Register `edit.assemble` and `delivery.render` as workflow step kinds once the workflows change is archived.
- Archive the change after verification.

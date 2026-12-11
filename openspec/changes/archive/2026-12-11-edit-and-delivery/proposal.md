# Proposal

## Why

Approved takes are the end of Studio today: to finish a film the maker downloads clips and rebuilds the cut
in another editor, losing which take, prompt and model made each second. The Edit and Delivery tabs (screens
07 and 08) close the road from approved take to delivered file inside Studio, on a timeline we own and can
render on the server.

## What Changes

- **Timeline**: our own timeline JSON (absolute frame timecodes, video and audio tracks, clips pointing at
  take versions or audio assets), saved as append-only versions and rendered by an ffmpeg worker in the
  render pool. Clips whose source take was superseded show "needs a look".
- **Assembly**: approved takes drop onto the timeline in shot-list order, snapped to downbeats when the
  project has a beat grid, using each two-take pair's marked cut point. Re-assembling never overwrites hand
  edits; it adds new approvals and flags changed ones.
- **Browser editor**: a simple built-in editor on the Edit tab: viewer, tracks, select, trim, split, delete,
  reorder by drag, frame stepping and undo. Every edit goes through one edit-operations API that the copilot
  and MCP also use ("tighten 12C").
- **Sound mix**: track and clip gain, fades, music ducking under voice, and loudness normalisation to each
  platform's target with a measured result.
- **Delivery**: platform presets (YouTube, Reels/TikTok, square, broadcast master, review proxy), a delivery
  checklist with automatic and manual items, caption sidecar files from voice lines, OTIO export for other
  editors, and a hand-off to client review.
- **Upscale**: upscale chosen shots on the maker's own GPU through a provider plugin, grade first, with the
  original kept and a quote before any paid run.

Use cases delivered: E1, E2, E3, E4, E5, E6 (plan items EDT-1 to EDT-6).

Out of scope: embedding HyperFrames or another third-party editor (a later option; the timeline JSON is
designed so it can be exported to one); colour grading beyond a per-clip LUT/basic adjustment; multicam,
nested sequences and effects beyond cuts, crossfades and fades; titles and motion graphics; publishing to
social platforms; collaborative real-time editing (one editor saves at a time, conflicts are refused).

## Capabilities

### New Capabilities
- `timeline`: the timeline document, its versions, needs-a-look on changed sources, and server rendering to
  a file.
- `assembly`: building or refreshing a timeline from approved takes in shot order, on the beat.
- `browser-editor`: editing a timeline in the browser through edit operations shared with the copilot.
- `sound-mix`: gain, fades, ducking and loudness targets measured on every render.
- `delivery`: platform presets, delivery checklist, captions, OTIO export and handing a cut to client review.
- `upscale`: grading and upscaling chosen shots with the original kept.

### Modified Capabilities
(none)

## Impact

- Depends on: `video-takes` (two-take pairs, marked cut point) and `music-and-voice` (audio assets with line
  text) from takes-and-edits; `take-review` and `client-review` from review-and-approval; `shot-list` and
  `beat-grid` from preproduction-and-references; `generation-providers`, `cost-quotes` and `model-licences`
  from generation-core; `roles-and-permissions`; foundations jobs (render pool) and media storage.
- New code: `apps/api/studio/edit/` (timeline schema, ops, assembly, ffmpeg graph builder, render and proxy
  handlers), `apps/api/studio/delivery/` (presets, checklist, OTIO, captions), web Edit and Delivery tabs.
- New dependencies: ffmpeg 7 in the api/worker image, `opentimelineio` (Apache-2.0). ffmpeg build licence is
  recorded for the open-source-release notices.
- New job kinds: `media.proxy`, `timeline.render`, `delivery.render`, `edit.upscale` (gen pool).

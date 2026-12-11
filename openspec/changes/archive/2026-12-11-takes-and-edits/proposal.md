# Proposal

## Why

With keyframes in place a shot still cannot move. Our own films show where the money goes after the
frame: video takes re-rolled whole when a few good seconds would do, the same edit made image by image,
paid re-renders for faults a crop or a retrim would fix, voices designed again for every line, and no
way to plan a blocking before generating. This change adds takes and the cheap ways to fix them, all on
the generation contract, quote path and lineage that generation-core built.

## What Changes

- Video takes in pairs: animate a shot's chosen keyframe as two takes (A and B) in one quote; the shot's
  pair type decides whether the better seconds of each are cut together or one take is kept whole;
  takes play side by side; a take can start from the last frame of the previous shot's chosen take.
- Batch edit: select several keyframes, give one instruction (logo on the jacket, outfit B); one
  traced job per image; the original kept and the edit stored as its child. A single "edit instead of
  re-render" is a batch of one.
- Salvage menu on a take that is not approved: retrim, punch-in, flip, insert, re-seed from the last
  good frame, then re-roll, in the order set by the salvage-ladder pack; free rungs run without a
  quote; flip is blocked where it would break continuity.
- Music and voice: a voice designed once per character and every line cloned from that one take;
  music cues from the music card's cue sheet; both through providers (local models on ComfyUI), each
  output recording where it belongs so the timeline can place it.
- Region edit: fix one region or one time range of a take without a new take, offered only when a
  model supports it; the original kept.
- Blender blocking: an LLM writes a Blender script from the shot plan, which runs in a locked-down
  server sandbox and renders a blocking still or animatic, attached to the shot as a reference.
- First hosted vendor (bring your own key) behind the same provider contract, quoting from the
  vendor's live price.

Use cases delivered: G8, G10, G11, G12, G13, G14, G15 (plan items GEN-6, GEN-11..15).

Out of scope: approving or rejecting takes with reasons and the sign-off that gates animation
(review-and-approval adds them; this change exposes a single "can animate" check it extends); the
timeline itself and placing audio on it (edit-and-delivery reads the placement hints recorded here);
upscaling (edit-and-delivery); writing the salvage-ladder pack content (learning-loop starter packs;
a built-in default order is used until one is installed); more than one hosted vendor.

## Capabilities

### New Capabilities
- `video-takes`: two-take pairs from a chosen keyframe, pair type, selects of the better seconds, side
  by side viewing, and the shot's chosen take.
- `batch-edit`: one instruction applied to many images as separate traced edits with originals kept.
- `salvage`: the ordered menu of cheaper fixes on a take, with continuity blocks on flip.
- `music-and-voice`: voices designed once and cloned per line, music cues from the cue sheet, with
  placement hints for the timeline.
- `region-edit`: spatial or time-range fixes inside a take where a model supports it.
- `blender-blocking`: LLM-written Blender scripts run in a sandbox to render blocking for a shot.

### Modified Capabilities
- `generation-providers`: adds a hosted vendor with the user's own key whose quotes use the vendor's
  live price (capability introduced by generation-core, archived before this change).

## Impact

- New API modules: `studio.takes` (pairs, takes, selects, salvage), `studio.edits` (batch, region),
  `studio.audio` (voices, lines, cues, clips), `studio.blocking` (script, sandbox runner),
  `studio.providers.<vendor>` (hosted vendor).
- New tables: `take_pairs`, `takes`, `take_selects`, `batch_edits`, `voices`, `voice_lines`,
  `audio_clips`, `blocking_runs`.
- New job kinds: `gen.take`, `gen.edit`, `gen.region_edit`, `gen.audio` (gen pool); `render.salvage`,
  `render.last_frame` (render pool, ffmpeg); `blocking.script` (llm) and `blocking.render` (render).
- New model steps: `video_region_edit` added to model settings.
- Web: Takes view on the shot workspace (pair player, selects), batch-edit bar, salvage drawer,
  region-edit tool, Voices and Music cues pages, Blocking panel.
- Dependencies: ffmpeg in the render worker image; a `studio-blender` sandbox container image
  (Blender LTS, no network).
- Depends on: generation-core (providers, quotes, keyframes, shot references, job monitor),
  preproduction-and-references (shots, pair type, screen direction, locks, music card cue sheet).

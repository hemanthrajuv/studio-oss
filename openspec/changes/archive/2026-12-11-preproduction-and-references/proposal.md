# Proposal

## Why

After Gate B the maker has an approved script and nothing between it and generation. The prototype
breaks a script down and drafts cards, but its breakdown is overwritten by a re-run, its cast and places
live only inside one film, shots exist only as prose in scene cards, and reference research has no home
in a multi-user app. Generation (next change) needs structured shots, reusable characters and places
with locked looks, and a passed Gate D before it can start, so this change builds that ground.

## What Changes

- Breakdown (Gate C): the approved script is broken into acts, scenes and beats with Shown / Said /
  Music / Conveys / Moves forward / Iconic frame / seconds and counted budgets, ported from the
  prototype brief. Every scene, beat, character, place and prop links back to script lines. Hand
  corrections are kept as overrides and survive a re-run. Each run is a new append-only version.
- Pre-production cards: character, location, prop, scene and music cards drafted one at a time in a
  suggested order from the approved breakdown, each versioned and approved like the writing stages.
  Scene and music cards also carry structured data (shot plans, cue sheet).
- Asset library: characters, locations and props as reusable assets, company-wide or per project,
  found by tags; each state (wet, night) is its own asset linked to its base.
- Character locks: a written descriptor plus a reference plate, versioned; a lock holds only after
  every image in its test set is marked pass.
- Shot list: shots created from approved scene cards (size, angle, lens, move, seconds, one action,
  cut inside or take whole), editable with append-only history, with a complexity score and band.
- Storyboard: one card per shot with a keyframe slot, status and chosen take, reordered by drag.
- Beat grid: drop in a song and get measured tempo, bars, downbeats and vocal regions; shot lengths
  can snap to beats or bars.
- References (Gate D): approving a character, location or prop card starts web research that proposes
  6–8 pictures and up to 5 facts; keep or skip each; add your own by upload, paste or link; research
  again with a steer; kept pictures feed the card writer. A project moodboard collects references and
  pins them to shots. Gate D reports whether generation may start.

Use cases delivered: P1, P2, P3, P4, P5, P6, P7, P8, R1, R2, R3, R4, D10 (plan items PRE-1..6, DEV-4).
P6's "suggests a model": this change records the complexity band; generation-core maps a band to a
model through model settings. R3's generation side and R4's block on generation are enforced in
generation-core, which reads the Gate D status defined here.

Out of scope: generating any image, video or audio (generation-core); generating a lock's test images
(generation-core adds a button; here test images are uploaded); reference roles on a shot and
duplicate detection (generation-core `shot-references`); call sheets and scheduling by location (P9,
later plugin); the timeline (edit-and-delivery); craft content packs (learning-loop).

## Capabilities

### New Capabilities
- `breakdown`: Gate C breakdown of the approved script with script-line links and re-run-safe manual
  corrections, plus pre-production cards drafted from it in a suggested order.
- `asset-library`: reusable characters, locations and props with states, scoped to company or project,
  found by tags and linked to breakdown elements.
- `character-locks`: versioned descriptor + reference plate per character, held only after a passed
  test set.
- `shot-list`: planned shots with framing, one action, pair type, append-only revisions, complexity
  score, and needs-a-look when their scene card changes.
- `storyboard`: the film as ordered shot cards with keyframe slot, status and chosen take.
- `beat-grid`: music analysis into tempo, bars, downbeats and vocal regions, and snapping shot lengths
  to it.
- `references`: web research, review and manual addition of reference pictures and facts, the
  moodboard, and the Gate D readiness status.

### Modified Capabilities
(none; foundations is not yet archived, and capabilities of earlier changes are used, not changed)

## Impact

- New API modules: `studio.preproduction` (breakdown, cards, shots, storyboard, beat grid),
  `studio.library` (assets, locks), `studio.references` (research, findings, moodboard, Gate D).
- New tables (migration in this change): `breakdown_elements`, `library_assets`, `project_assets`,
  `character_locks`, `lock_tests`, `shots`, `shot_revisions`, `music_tracks`, `references`,
  `reference_links`, `research_runs`.
- New job kinds: `preproduction.breakdown`, `preproduction.card` (llm), `references.research`,
  `references.fetch` (llm), `beatgrid.analyze` (render).
- Model gateway use: web-tool research calls and image inputs for card writing (gateway options added
  here, see design).
- Web: Breakdown, Cards, Library, Character lock, Shots, Storyboard, Music grid and References screens.
- Dependencies: `librosa` and `soundfile` (beat grid); optional `demucs` for vocal separation.
- Depends on: foundations, people-and-roles (permissions, item types, shares), projects-and-board
  (stage kinds, checklist files, gate registries, activity-log), development-stages (`work_items`
  versions, notes, `story_facts`).

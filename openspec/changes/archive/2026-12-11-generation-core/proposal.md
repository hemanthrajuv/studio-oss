# Proposal

## Why

Pre-production now ends with shots, locked characters, kept references and a Gate D status, but nothing
can make a picture. The prototype only lists models in a config file (`registry.py`, `wired: false`).
Makers lose most of their spend to redo rounds and to runs started without a price, and cannot say which
prompt, references and seed made a frame. This change adds the generation engine every later step
(takes, edits, review, learning) runs on: provider plugins, model choice per step, licence warnings,
quotes before spend, and keyframes with full lineage.

## What Changes

- Provider plugins with `estimate()`, `generate()`, `status()` (and optional `cancel()`), discovered by
  entry point. Ship a `mock` provider (tests, demos) and a local `comfyui` provider that runs image,
  video and audio workflows stored as templates and reports progress, wall time and peak GPU memory.
  Credentials stay encrypted in the user's own database, never in the repo or logs.
- Model catalogue and settings: a model for each step (keyframe draft, keyframe final, image edit,
  video draft, video final, music, voice) per company, overridden per project, and a video model per
  shot complexity band, so the shot list's band suggests a model.
- Model licences: commercial use, research-only, territories, credit line and display limits per
  model, checked against the project's intended use; warnings must be acknowledged and are recorded.
- Cost quotes: every run is quoted from the provider's estimate; paid runs need an explicit yes;
  a yes that would pass the project's budget is refused; local runs show estimated GPU time.
- Keyframes: draft keyframes to find the frame, finals rendered only from a chosen draft, with full
  lineage (prompt as typed and as sent, each prompt part's source, presets, references, lock
  versions, model, seed, settings, quote, earlier and later versions). Gate D must be passed
  before keyframes are generated. Lock test images can now be generated.
- Shot references: a shot's references with a stated role each, seeded from its characters, places,
  props and pinned moodboard items; references that teach the same thing are flagged.
- Preset chips: lens, size, angle, move and light chips read from installed packs; each adds its
  prompt text and shows its source.
- Job monitor: what is running, queued or failed across a project, live, with the real error, retry
  and cancel.

Use cases delivered: G1, G2, G3, G4, G5, G6, G7, G9, G16 (plan items GEN-1..5, GEN-7..10); completes
R3 and R4 on the generation side and the "suggests a model" part of P6.

Out of scope: video takes, batch edit, salvage, music and voice steps, region edit, Blender blocking and
the first hosted vendor (takes-and-edits); approval sign-off of keyframes and rejection flags
(review-and-approval); prompt library versions and model ratings (learning-loop, which fills the
`prompt_version_id` this change reserves); the content-pack format beyond the preset fields read here
(learning-loop).

## Capabilities

### New Capabilities
- `generation-providers`: the provider plugin contract, discovery, credentials, the mock and local
  ComfyUI providers, and generation runs with their measured cost and time.
- `model-settings`: the model catalogue and the model chosen per step, per company and project, and
  per complexity band.
- `model-licences`: licence facts per model and warnings when a model does not fit the project's use.
- `cost-quotes`: quotes from provider estimates, the explicit yes for paid runs, and the project budget as a hard limit.
- `keyframes`: generating draft and final start frames for shots with full lineage and versions, and
  lock test images.
- `shot-references`: the references attached to a shot, each with a role, and duplicate detection.
- `preset-chips`: chips from installed packs that add sourced prompt text.
- `job-monitor`: the live list of a project's jobs with errors, retry and cancel.

### Modified Capabilities
(none)

## Impact

- New API modules: `studio.providers` (contract, registry, credentials, mock, comfyui),
  `studio.generation` (catalogue, settings, licences, quotes, runs, keyframes, shot references,
  prompt assembly), `studio.presets`, job monitor routes in `studio.jobs`.
- New tables: `provider_accounts`, `model_catalog`, `model_settings`, `model_licences`,
  `project_usage`, `comfy_workflows`, `quotes`, `generation_runs`, `keyframes`,
  `shot_references`, `preset_entries`.
- New job kinds: `gen.keyframe`, `gen.lock_test` (gen pool).
- Web: Models settings (company and project), Providers, Shot workspace (chips, references, prompt,
  quote dialog, keyframe strip and lineage panel), Job monitor.
- Dependencies: `cryptography` (credential encryption), `imagehash` + Pillow (duplicate detection),
  `httpx`/`websockets` (ComfyUI); a tiny `packs/camera-basics` preset pack.
- Infrastructure: ComfyUI on the dev box GPU, reached over the SSH tunnel like the database.
- Depends on: foundations, people-and-roles (permissions, `usage.record`), projects-and-board
  (`gates.require_passed`, `budgets.check`, activity), preproduction-and-references.

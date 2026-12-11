<!-- SPDX-License-Identifier: CC-BY-4.0 -->
# Content packs

Packs hold the craft Studio ships as plain files: preset chips, rubrics, prompt templates, scenarios with
benchmark priors, and short craft notes. Anyone can read, change or add one without touching code. Every
entry cites where its idea comes from, and every pack is checked by one command that never calls a model.

Licence: packs are CC-BY-4.0 (the application core is AGPL-3.0). Entries are written fresh: cite a source,
never copy its text.

## Starter packs

| Pack | What it holds |
|---|---|
| `camera-presets` | Preset chips for shot size, angle, lens (as field of view) and camera move |
| `lighting-presets` | Preset chips for light setups and times of day |
| `composition-rubric` | Rubrics `keyframe-basics` and `take-basics` that automatic checks score against |
| `model-templates` | Prompt templates for keyframes (image models) and takes (image-to-video models), plus notes |
| `scenarios` | Kinds of shot matched from the shot plan, and benchmark priors per model |
| `story-rubric`, `story-craft` | The rubric and craft notes the writing stages use (development-stages) |

## Layout

```
packs/<name>/
  pack.yaml              the manifest
  entries/**/*.yaml      entries; a file holds one entry, or `entries:` with a list of them
  entries/**/*.md        an entry as Markdown: YAML front matter, then the body (becomes `text`)
  tests/*.yaml           the pack's own tests
```

`pack.yaml`:

```yaml
name: camera-presets        # the folder name
title: Camera presets       # optional display name
version: 1.0.0
licence: CC-BY-4.0
description: What the pack is for, in a sentence or two.
maintainers: [Studio]       # optional
sources: []                 # optional, pack-wide references
files: [rubric.yaml]        # optional: list entry files instead of using entries/
```

## Entries

Every entry has `id` (lower-case, `a-z 0-9 . _ -`, unique in the pack), `kind`, `title`, at least one
source, and optional `tags`. A source is a title with an optional link and access date, or a plain string
for a book or lecture:

```yaml
sources:
  - title: Close-up (Wikipedia)
    url: https://en.wikipedia.org/wiki/Close-up
    accessed: 2026-12-10
  - Robert McKee, Story (1997)
```

Quote any plain-string source that contains ": " (YAML would otherwise read it as a mapping). Starter
packs cite at least one public page by link for every entry. Unknown fields are refused, so typos fail.

| Kind | Fields |
|---|---|
| `preset` | `group` (size, angle, lens, move, light), `label`, `phrase` (the text added to the prompt), `why`, `match` (shot-plan values that preselect the chip: `size`, `angle`, `lens_mm`, `move`) |
| `rubric` | `pass_threshold` (or `pass_mark`), `applies_to` (keyframe, take, ...), `criteria`: each `key` (or `id`), `name`, `weight`, `critical`, and at least one of `question`, `how`, `guidance` |
| `prompt` | `key`, `scenario` (optional), `model_families`, `text` with `{{variable}}` placeholders, `variables` (exactly the placeholders used), `samples` (values for the pack tests) |
| `scenario` | `key`, `label`, `description`, `match` (shot-plan field → allowed values, or `{min, max}`), `priority` (higher wins when several match), `default` (one scenario is the fallback) |
| `benchmark` | `scenario`, `model` (catalogue model id), `benchmark`, `metric`, `score` (as published), `date`, `higher_is_better`, `note` |
| `note` | `text` (Markdown), `stage` (optional) |

Scenario `match` fields: `size`, `angle`, `lens_mm`, `move`, `seconds`, `people` (number in frame),
`has_text`, `output` (keyframe or take). Values compare case-insensitively.

Benchmark priors are raw scores. A benchmark under scenario `general` is a model's prior for every
scenario that has no benchmark of its own for that model; normalise scores within one benchmark only.

## Tests

`tests/*.yaml` lists checks. Each names a `rule`, optionally the `entries` it covers (default: every entry
the rule applies to) and the rule's parameters:

```yaml
tests:
  - rule: rubric_weights_sum_to_one
  - rule: rubric_criteria
    entries: [keyframe-basics]
    keys: [gaze, identity, outfit, prop_count, scale, morph]
  - rule: prompt_renders
    expect: ["not at the camera"]
  - rule: no_brand_names            # presets' phrase by default; `field: text` for prompts
  - rule: max_words
    field: phrase
    max: 20
  - rule: linked_source
```

| Rule | Checks |
|---|---|
| `rubric_weights_sum_to_one` | criterion weights add up to 1 (`tolerance`, default 1e-6) |
| `rubric_criteria` | the rubric has exactly these criterion `keys` |
| `prompt_renders` | every sample renders with no placeholder left, contains each `expect` and no `forbid` phrase |
| `no_brand_names` | the `field` names no camera, lens, film or lighting brand (plus `extra` words) |
| `max_words` | the `field` has at most `max` words |
| `benchmarks_reference_scenarios` | each benchmark's scenario is a scenario in the pack |
| `one_default_scenario` | exactly one scenario is the default |
| `linked_source` | every entry cites at least one source with a link |

## Commands

Run from `apps/api`:

```
uv run python -m studio.packs test ../../packs         # validate every pack and run its tests
uv run python -m studio.packs test ../../packs/scenarios   # one pack
uv run python -m studio.packs audit ../../packs --require-urls --only camera-presets lighting-presets composition-rubric model-templates scenarios
uv run python -m studio.packs index ../../packs        # the craft-index rows, as JSON
```

A failure names the pack, the entry and the rule, for example
`FAIL composition-rubric: keyframe-basics: rule rubric_weights_sum_to_one: weights sum to 0.9, expected 1`.
The test command holds the model gateway on the fake adapter, and `make test` runs it over `packs/`.

## Adding a pack

1. Make `packs/<name>/pack.yaml` and an `entries/` folder.
2. Write entries; cite a public page for each, in your own words.
3. Add `tests/*.yaml` with the rules that keep the pack honest (weights, renders, no brand names, links).
4. Run `uv run python -m studio.packs test ../../packs/<name>` and the audit until both pass.

The app loads packs at start and on reload; a pack that fails validation is skipped (none of its entries
install) and named in the health check, while the others still load.

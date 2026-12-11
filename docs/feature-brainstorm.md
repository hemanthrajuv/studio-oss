# Studio feature brainstorm (2026-12-04)

Brainstorm only, not a commitment. Studio is open source (AGPL core, optional `ee/`), so every idea
below is placed where it would live: **core**, a **plugin**, or a **content pack**. Private material
(course notes, personal skills, account rules) is never shipped; packs are written fresh or contributed
under an open licence.

## How Studio is split for open source

| Layer | What lives there | Licence | Who adds to it |
|---|---|---|---|
| Core app | Projects, board, script, breakdown, shots, edit, review, copilot shell, traces, evals engine | AGPL-3.0 | Maintainers + PRs |
| Provider plugins | One adapter per model vendor (OpenRouter, Kling, Higgsfield, Runway, local ComfyUI...) behind one interface: `estimate()`, `generate()`, `status()` | AGPL or MIT per plugin | Anyone; vendor keys stay with the user |
| Tool plugins | Editor embed (HyperFrames, Apache-2.0), Blender, OTIO export, audio tools | Each keeps its own licence + attribution | Anyone |
| Content packs | Prompt templates, preset chips, rubrics, craft notes as plain files (YAML/Markdown) with tests | CC-BY-4.0 (content), sample media CC0 only | Community; versioned like code |
| `ee/` (optional) | Org SSO, audit export, hosted billing | Commercial | Maintainers |

Rules for packs: every preset names its source; no copied course text; each prompt enters as a
candidate and must beat the live version in evals before it is marked "live".

## Asked for (all gaps today)
| Feature | Layer |
|---|---|
| Assign tasks to people, due dates, "my tasks" across films | Core |
| Camera/lens/move/light preset chips that stack prompts from the library | Core UI + content pack |
| Multi-shot batch edit: select takes, one instruction (logo on jacket, outfit B), one traced job per image | Core (job fan-out) + provider plugins |

## From competitors
Sources mostly Jan–Sep 2026; few found for Sept–Dec. Unverified items marked.

| Area | Feature | Who has it | Studio | Layer |
|---|---|---|---|---|
| Ideation | Node canvas; agent turns a sentence into a workflow | Flora, Krea, Freepik Spaces, Higgsfield Canvas | Gap | Core (workflow templates exist) |
| Ideation | Moodboards feeding generation | Firefly Boards, Luma Boards | Partial | Core |
| Script | Script → shot list / storyboard | LTX Studio | Partial | Core |
| PM | Shot list by setup, schedule by location/day-night, call sheets, stripboard | StudioBinder | Gap | Plugin |
| Consistency | Saved characters / props reused across shots | Higgsfield, Kling Elements, LTX | Partial | Core |
| Consistency | Multi-image references holding identity | Google Flow / Veo 3.1 | Gap | Provider plugin |
| Consistency | Trainable identity model | Higgsfield Soul ID | Gap | Provider plugin |
| Camera | Start/end keyframe control | Runway, Luma, Flow | Gap | Core + providers |
| Camera | Change angle / relight a finished clip | Higgsfield | Gap | Provider plugin |
| Camera | Multi-shot in one generation | Kling 3.0, Seedance 2.5 | Gap | Provider plugin |
| Camera | Next shot from a clip you like; extend | Flow | Gap | Core |
| Camera | 3D scene for new angles | Higgsfield | Planned (Blender) | Tool plugin |
| Image edit | Wardrobe swap | Higgsfield | Gap | Provider plugin |
| Image edit | Batch edit across images | API only (no polished UI found, unverified) | Gap | Core |
| Image edit | Outpaint, reframe, upscale, background removal | Most | Gap | Provider / local plugin |
| Video edit | Edit part of a shot by prompt, no re-roll | Runway Aleph, Luma Modify, LTX Retake | Gap | Provider plugin |
| Video edit | Timeline over AI clips | Higgsfield, Firefly | Planned | Tool plugin (HyperFrames) |
| Performance | Motion control; performance capture + voice change | Kling, Runway Act-Two | Gap | Provider plugin |
| Audio | Native audio, voice clone, stems, SFX search | Veo 3.1, Higgsfield | Gap | Provider / tool plugin |
| Review | Frame-accurate comments, compare viewer | Frame.io | Partial | Core |
| Delivery | Publish to social / ads | Higgsfield | Skip for now | Plugin later |
| Cost | Quote before run; per-member usage | Higgsfield | Gap | Core (uses `estimate()`) |
| Models | Many vendors in one app | Firefly, Flora, LTX | Have | Core |

## Craft knowledge, rebuilt as open content packs
We have private craft notes and skills that show what these packs should contain. They are a guide
only: the packs are written fresh, with sources cited, and nothing private is copied in.

| Pack | Contents | Feeds |
|---|---|---|
| `camera-presets` | Lens (in field-of-view degrees), moves, angles, shot sizes, each with its prompt phrase and a one-line "why" | Preset chips; copilot explanations |
| `lighting-presets` | Key/fill ratios, motivated sources, time of day, skin-tone-safe setups | Preset chips; rubric checks |
| `composition-rubric` | Off-centre framing, eyelines, 180° rule, no staring at the lens | Default eval rubric for keyframes |
| `salvage-ladder` | Retrim, punch-in, flip, insert, re-seed from last frame, then re-roll | Menu on a rejected take before paying again |
| `spend-guard` | Free local → cheap draft → paid final; cost per finished second | Cost quote + approve-before-spend step |
| `edit-checks` | Cut points, pacing curve, opening 3-second hook | Edit tab review |
| `story-rubric` | Want/need, specificity, hook | Brainstorm and script review |
| `model-templates` | Prompt structure per model family (e.g. Seedance multi-shot spine) | Prompt library starters |

`craft.db` in the app: a SQLite full-text index built from the installed packs at startup, so the
copilot can search and cite them. Rebuilt from files, never hand-edited; no private DB ships.

## Where Studio is different
Rubrics and evals, prompt versions learned from rejections, model picks updated by team ratings, full
traces, and all of it in open, forkable files.

## Suggested shortlist
1. Assignments + my tasks
2. Preset chips + `camera-presets` / `lighting-presets` packs
3. Batch edit of selected takes
4. Provider plugin interface with `estimate()` → cost quote
5. Partial-shot edit via provider plugins
6. Frame-accurate review with compare
7. Reusable characters and props
8. Salvage menu on rejected takes

## Before going public
- Contributor guide covering the three layers, and a pack template with a test.
- DCO sign-off and a licence header check in CI.
- Purge private content from git history: course notes, personal skills, private network addresses, and any sample media without a clear licence.
- Remove the stills from THE COUNT unless you release them as CC0.

## Moat
The full craft database stays private and is not part of the product. The open repo ships a lighter starter pack; hosted Studio uses the full one.

## Public benchmarks to validate Studio (names from memory, verify current versions before use)
The claim to prove is *lift*: same model, raw prompt vs Studio pipeline (library prompt + presets + rubric retry).
| What it tests | Benchmark |
|---|---|
| Text-to-image prompt adherence | GenEval, GenAI-Bench, T2I-CompBench |
| Video quality and consistency | VBench / VBench-2.0, EvalCrafter, T2V-CompBench |
| Image editing (batch logo/outfit edits) | GEdit-Bench, ImgEdit, MagicBrush |
| Character identity across shots | ArcFace face-similarity on a fixed cast set; ViStoryBench (multi-shot story) |
| Camera control | CameraBench; camera-pose error on RealEstate10K-style clips |
| Lip-sync | SyncNet LSE-C / LSE-D |
| Human preference | Blind A/B on Studio vs raw; compare against Artificial Analysis arena rankings |
| Copilot usability | SUS questionnaire, task time with 5–8 real filmmakers |
Own metrics: re-rolls per approved shot, cost per finished second, rejection repeat rate.

# Tasks

## 1. Schema and permissions

- [x] 1.1 Alembic migration adding `breakdown_elements`, `library_assets`, `project_assets`, `character_locks`, `lock_tests`, `shots`, `shot_revisions`, `music_tracks`, `references`, `reference_links`, `research_runs` with `company_id`, RLS policies and grants; verify `alembic upgrade head` / `downgrade -1` succeed and the foundations isolation test, extended to the new tables, passes
- [x] 1.2 Register `library.manage` (owner, producer) and item types `shot`, `library_asset`, `reference`, `music_track` (url, title, `shares.visible` filtering); guard routes with `projects.view` / `content.edit` / `content.approve`; verify pytest that a reviewer gets 403 on an edit route, a client sees only shared shots, and projects-and-board's activity route-walk test passes for every new mutating route

## 2. Breakdown

- [x] 2.1 Port `BREAKDOWN_SCHEMA` (with `script_lines` / `first_line`), the breakdown brief and `breakdown_md` into `studio.preproduction.briefs`; verify a unit test renders Markdown from a fixture and the schema accepts the fixture
- [x] 2.2 Job `preproduction.breakdown`: requires an approved script, calls the gateway (fake in tests), writes a version with `based_on` and creates elements with line links (out-of-range → no link + audit line); verify pytest for run, "approve the script first", and out-of-range link
- [x] 2.3 Merge on re-run with overrides, added elements and tombstones (fuzzy cast match ≥0.9 reported in audit); verify pytest: rename survives re-run, removed prop stays removed with audit note, added element kept
- [x] 2.4 Element routes (add, edit, remove, relink to asset) writing a version "by you"; server-side budget counts; verify pytest for each route and that counts match the fixture
- [x] 2.5 Ship `checklists/breakdown.yaml`, register `gate_requirement`/`gate_snapshot` for `breakdown` and `next_steps`; breakdown versions approved through development-stages routes; needs-a-look when the script is re-approved; verify pytest: Gate C pass with open boxes needs anyway, pass refused without an approved breakdown, re-approved script marks the breakdown needs a look

## 3. Pre-production cards

- [x] 3.1 `POST cards/setup` creating card items and project assets from approved breakdown elements, idempotent, with computed suggested order and "next"; verify pytest: second setup after one new prop adds exactly one card; order matches the rule
- [x] 3.2 Port `CARD_SHAPE`, `PROMPT_RULE` and `briefs.card()`; job `preproduction.card` with house lessons, related approved cards and kept pictures as gateway image inputs (gateway `images=` option for claude_cli, anthropic, fake); extract ```prompt blocks into `data.prompts`; verify pytest with the fake adapter that pictures are passed and recorded in `pictures_used`
- [x] 3.3 Structured scene (shot plans per beat) and music (cue sheet) card outputs with Markdown rendered from data; verify pytest that a three-beat scene fixture yields three shot plans
- [x] 3.4 Cards needs-a-look when a newer breakdown is approved; verify pytest

## 4. Asset library and locks

- [x] 4.1 Library routes: list with kind/tag/scope/name filters, create, edit, states, use in project, promote; visibility rules for project-scoped assets; verify pytest for each spec scenario including "not listed in another project" and promote keeping history
- [x] 4.2 Character locks: create version (prefill descriptor from the approved card's Look section), immutable versions, default five-test set from `lock_tests.yaml`, upload test image, verdicts, held/failed/superseded transitions; verify pytest for all-pass → held, one fail → not held with note, new held supersedes old, verbatim descriptor from `GET .../lock`

## 5. Shots and storyboard

- [x] 5.1 `shots/from-cards` from approved scene card shot plans (no duplicates), create/edit/archive with a revision per change; verify pytest for creation from a fixture card, idempotency, and revision history
- [x] 5.2 One-action heuristic warning and split (seconds divided, two revisions); verify pytest with the spec's two-action example and a single-action negative case
- [x] 5.3 Complexity score, band and factors recomputed on edit; verify pytest for the "hard shot" example and that changing the move lowers the score and is recorded
- [x] 5.4 Needs a look on scene card re-approval with per-field diff, accept chosen fields, dismiss; verify pytest
- [x] 5.5 Reorder shots within a scene and scenes as blocks, board-frame upload; verify pytest that order changes for all readers, codes unchanged, revisions written, and 403 for a reviewer

## 6. Beat grid

- [x] 6.1 Job `beatgrid.analyze` (render pool) with librosa tempo/beats, bar-phase downbeats and vocal regions (demucs if installed, else labelled estimate); verify pytest on a synthesized 120 BPM 4/4 click fixture (tempo ±1, downbeat every fourth beat) and a refused non-audio file
- [x] 6.2 Project beat grid (track + offset) and snap to beats or bars with `keep_length` and undo; verify pytest that cuts land on downbeats, minimum one beat, kept shot unchanged, undo restores seconds

## 7. References and Gate D

- [x] 7.1 Safe fetch module (scheme, DNS resolve-then-connect, private range block on every redirect, size cap, image sniff); verify pytest against a local test server for allowed image, loopback, 10.0.0.1, 169.254.169.254, ::1, redirect-to-private and oversize
- [x] 7.2 Port `RESEARCH_SCHEMA` and `briefs.research()`; job `references.research` with gateway `web=True` option (fake returns canned findings), picture download, refused list, facts written as proposed story facts with source; single running run per asset; trigger on character/location/prop card approval; verify pytest for each spec scenario
- [x] 7.3 Review and manual add routes (keep/skip/edit, upload, paste, link), research again with steer keeping earlier decisions, moodboard and pin-to-shot links; verify pytest for each scenario
- [x] 7.4 Gate D status (`references_status`) registered as `gate_requirement("references")` with `checklists/references.yaml` and `GET /projects/{pid}/gates/references`; verify pytest for "missing picture", "ready", and a pass with approve anyway refused while findings wait

## 8. Web screens

- [x] 8.1 Breakdown screen (stripboard, element panel with script lines, budgets, audit, Gate C) using the generated client; verify Playwright: run breakdown (fake adapter), rename a character, re-run, name kept
- [x] 8.2 Cards list and card page with References panel; verify Playwright: set up cards, draft and approve a location card, keep one proposed picture and skip another, Gate D panel updates
- [x] 8.3 Library and lock panel; verify Playwright: create a state, upload five test images, mark all pass, lock shows held
- [x] 8.4 Shots table and Storyboard with drag reorder and board-frame upload; verify Playwright: create shots from a scene card, drag 12C first, reload, order kept
- [x] 8.5 Music grid screen (waveform, bars, vocal regions, offset, snap, undo) shown only when the project template has music; verify Playwright with the click-track fixture: snap to bars then undo

## Workflow follow-up

- Archive the change after verification.

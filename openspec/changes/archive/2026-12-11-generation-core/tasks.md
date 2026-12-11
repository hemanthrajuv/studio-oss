# Tasks

## 1. Schema and permissions

- [x] 1.1 Alembic migration: `provider_accounts`, `model_settings`, `model_licences`, `project_usage`, `comfy_workflows`, `quotes`, `generation_runs`, `keyframes`, `shot_references` (tenant, RLS) and global `model_catalog`, `preset_entries` (read-only to `studio_app`); FK on `shots.chosen_keyframe_id`; backfill `project_usage` as private; verify upgrade/downgrade and the extended isolation test pass
- [x] 1.2 Register `generation.spend`, `models.manage`, `providers.manage`, `jobs.manage` with default grants and item types `keyframe`, `quote`; use existing `generation.run`, `projects.edit`, `content.edit`; verify pytest that an artist can quote but not accept a paid quote, a director can, and the activity route-walk test passes for new mutating routes

## 2. Provider contract, credentials, mock

- [x] 2.1 Provider protocol, `GenRequest`/`Estimate`/`Status` models, entry-point registry with kept load errors, catalogue rebuild at startup; verify pytest with a test plugin and a broken plugin (app starts, broken listed unavailable)
- [x] 2.2 Encrypted `provider_accounts` (HKDF + AES-GCM), masked read, test endpoint, log redaction, `rotate-key` command; verify pytest that no API response or captured log contains the secret, last four shown, rotate keeps it decryptable
- [x] 2.3 Mock provider (deterministic PNG, fixture video/audio, optional test price, cancel); verify pytest: same prompt+seed → identical bytes; non-zero price option estimates as set
- [x] 2.4 `docs/providers.md` describing the contract with the mock provider as the sample plugin; verify the doc's code snippet is imported and run by a doctest-style pytest

## 3. Runs in the generation pool

- [x] 3.1 Generation handler: generate → poll status with lease renewal and progress events → store outputs as media → write `generation_runs` (verbatim error, charged flag, no auto-retry when charged); provider cancel on job cancel; verify pytest with the mock provider for success, provider failure text kept, charged failure not retried, cancel forwarded

## 4. ComfyUI provider

- [x] 4.1 Template format (graph + bindings), built-in image, image-edit, video and audio templates, `comfy_workflows` CRUD; verify pytest that bindings write prompt, seed, size and reference names into the right nodes
- [x] 4.2 Client: upload refs, queue prompt, WebSocket progress, history, download, `/system_stats` peak memory, interrupt/queue delete, rolling GPU-seconds estimate; verify pytest against the recorded fixture server: progress events, wall time and peak memory recorded, unreachable server fails with connection error and no charge

## 5. Model settings and licences

- [x] 5.1 Catalogue API with availability reasons; company and project step settings, band mapping, resolution order and refusal rules; verify pytest for override, "choose a model for this step", wrong kind, unavailable model, and band suggestion on the shot list API
- [x] 5.2 Licence defaults file, company overrides, project usage, `licence_warnings()` and credit lines; verify pytest: private default shows no warning, research-only on client warns, barred territory named, credits list both lines

## 6. Quotes and the budget limit

- [x] 6.1 Quote creation from estimates with stored request, items, GPU time, warnings, 15-minute expiry; free + no warnings auto-run; verify pytest for paid quote (nothing run yet) and local auto-run
- [x] 6.2 Accept: spending right, expiry, re-estimate (price rise → 409 new quote), warning acknowledgement, `budgets.check` with reservations under a project advisory lock, `accepted_via`, then enqueue; `usage.record` per finished run with actual cost; verify pytest for each spec scenario including the $46/$50 budget, no budget set, and two concurrent accepts that together would pass the budget (one refused)

## 7. Shot references and preset chips

- [x] 7.1 Shot references: seed from lock plates, asset pictures and pinned refs; required role; dHash and same-subject duplicate flags; model limit warning with order; verify pytest for each spec scenario
- [x] 7.2 Minimal pack preset loader for `entries/*.yaml` of kind `preset` (skips invalid entries with warnings), `GET /presets`, group selection rule, preselect from shot plan; `packs/camera-basics` with sourced entries; verify pytest with a fixture pack (invalid entry skipped, one-per-group, light multi, 35 mm preselected)

## 8. Keyframes

- [x] 8.1 Prompt assembly with tagged parts (verbatim lock descriptors, wardrobe rule, chips) and lint; verify unit tests: descriptor byte-identical in prompt, wardrobe rule replaces outfit text, "hard hat off" and a camera brand produce warnings
- [x] 8.2 Draft keyframe quote and run with Gate D check via `gates.require_passed` (409 gate_closed naming missing items); `output_completed` hook fired, lineage snapshot (refs with checksums, chips with pack version, lock versions, licence ack); verify pytest with the mock provider for four drafts with distinct seeds and the Gate D refusal
- [x] 8.3 Final from chosen draft, re-roll, choose keyframe (storyboard slot), earlier/later links; verify pytest: "choose a draft first", final records draft as parent with same prompt and refs, choose updates the shot
- [x] 8.4 Needs-a-look on lock superseded and pack version change; lock test image generation through quotes; verify pytest for both scenarios and five generated test images attached as generated

## 9. Job monitor

- [x] 9.1 Project job list with filters and targets, per-project SSE events, retry (new quote for paid) and cancel permissions; verify pytest: failed filter, verbatim "CUDA out of memory", paid retry returns a quote linked by `retry_of`, other tenant 404

## 10. Web screens

- [x] 10.1 Settings → Models and Providers, project settings (overrides, usage, credits); verify Playwright: set company and project keyframe models, see the licence badge, save a provider key and see only the last four
- [x] 10.2 Shot workspace: chips, references with roles and flags, prompt parts and lint, quote dialog with acknowledgement and budget remaining, keyframe strip and lineage panel; verify Playwright with the mock provider: generate two drafts, choose one, quote a paid final (mock price), accept, see the final with its lineage naming the draft
- [x] 10.3 Job monitor page with live updates; verify Playwright: start a mock job, watch it reach succeeded without reload, retry a failed mock job

## Workflow follow-up

- Archive the change after verification.

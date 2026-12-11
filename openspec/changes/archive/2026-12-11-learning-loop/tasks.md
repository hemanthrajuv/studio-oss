# Tasks

## 1. Data and permissions

- [x] 1.1 Migration for `traces`, `trace_spans`, `company_prompts` (unique per company and key), `company_prompt_versions` (immutable-text trigger), `prompt_promotions` (append-only), `rejection_clusters`, `company_rubrics`, `company_rubric_versions`, `eval_sets`, `eval_cases`, `eval_runs`, `eval_results` with company_id RLS, `pack_entries` and `packs_installed` (instance-wide, read-only grant to `studio_app`), and `model_calls.prompt_version_id`; verify upgrade/downgrade succeed, the isolation test covers the tenant tables, an UPDATE of a company version's text fails, and no table holds shipped prompt text (that lives in the library file, 4.5)
- [x] 1.2 Register `traces.view`, `learning.view`, `prompts.edit`, `prompts.promote`, `evals.manage`, `evals.run` with people-and-roles `register()`; verify the permission-table test lists them per role and a client gets 403 on `/traces` and `/prompts`

## 2. Content packs

- [x] 2.1 Pack schema (manifest + entry kinds preset, rubric, prompt, scenario, benchmark, note; source required) and validator; verify pytest with fixture packs: valid pack passes, missing source fails naming the entry
- [x] 2.2 Declarative pack tests runner and CLI `python -m studio.packs test <path>` / `index`; add it to CI over `packs/`; verify a fixture rubric with weights summing to 0.9 fails with the rubric and rule named, and the command uses the fake adapter only
- [x] 2.3 Loader: validate, rebuild `pack_entries` + `packs_installed` transactionally, skip invalid packs, report in `/health`, fill generation-core's `preset_entries` from `preset` entries, `POST /packs/reload`; verify pytest: one bad pack of four → three load and health names the bad one; removing a pack removes its entries; existing preset-chip tests still pass
- [x] 2.4 Craft index search and entry endpoints (`/packs`, `/packs/{name}/entries/{id}`, `/packs/search`) with Postgres full-text; verify pytest search for "gaze" returns the expected entry with sources
- [x] 2.5 Starter packs written fresh (CC-BY-4.0, a public source per entry, no course text): `camera-presets` (folds in `camera-basics`), `lighting-presets`, `composition-rubric` (rubrics `keyframe-basics` and `take-basics`, matching review's built-in keys), `model-templates`, `scenarios` (scenario keys with shot-list match rules and benchmark priors with benchmark name and date); verify `python -m studio.packs test packs/` passes and a licence/source check script finds no entry without a source
- [x] 2.6 Web: pack entry page `/packs/[pack]/[entry]` (text, pack, licence, sources); verify Playwright opens an entry from search

## 3. Run traces

- [x] 3.1 Tracer (context-local trace per claimed job, `span()` manager, 8 KB excerpts with payload assets, redaction) wired into the job runner, model gateway (`llm` spans with tokens, cost, prompt version) and the generation run function (`generation` spans); verify pytest: every registered job kind run with fakes yields one trace with ≥1 span, a failed step records the error, a secret-like key is redacted
- [x] 3.2 Subject links: outputs' lineage carries `trace_id`; `verdict_recorded` appends a `human` span; rejection and failed checks set the producing span's flag; auto-check judge writes a `judge` span; verify pytest on a mock-provider take: reject → trace has generation, judge and human spans with the flag on generation
- [x] 3.3 Trace endpoints (list with filters and totals, detail, payload, `/jobs/{id}/trace`) under `traces.view`; verify pytest for filters, totals, other tenant 404, client 403
- [x] 3.4 Web: `/traces` list and `/traces/[id]` waterfall (kind colours, flagged spans, span panel, Copy as JSON) and "Open the full trace" on the take page; verify Playwright from a seeded rejected take to its flagged span

## 4. Prompt library

Numbers 4.1–4.4 are from the first plan; 4.5–4.8 were added by the library amendment (2026-12-11) and come first.

- [x] 4.5 Library file: `studio.library` schema (`meta`, `prompts`, `prompt_versions`, `rubrics`, `rubric_versions`, `eval_sets`, `eval_cases`), read-only loader cached by digest (`STUDIO_LIBRARY_PATH`, `mode=ro`), and CLI `build` (from `library/library.sql`) and `dump` (canonical, sorted); commit the first `library/library.sqlite` and `library.sql`; verify pytest: dump → build → dump is identical, the loader refuses to open the file writable, a promotion test leaves the file's sha256 unchanged
- [x] 4.6 `library check [--base <ref>]`: drift (dump of the file vs `library.sql`), dirty file (extra table, index or trigger, wrong `user_version`, free pages, `-wal` companion, integrity), append-only against base (text, variables or criteria changed, row deleted), pack drift, registered keys without a row; add it to `make test`; `.gitattributes` (`diff=sqlite3 merge=binary`), `scripts/sqlite-textconv` and `make setup` git config; verify pytest with fixture files for each failure naming the row, and a temp repo where `git diff` on a changed file prints SQL
- [x] 4.7 `import-packs` and `import-defaults`: pack prompt and rubric entries whose text differs become new library versions (`source=pack`); new code-registered keys become v1; seed the library from the starter packs (including review's rubric keys); verify pytest: an edited fixture pack prompt adds v2 and leaves v1, a re-run adds nothing, the check passes on the repo afterwards
- [x] 4.8 `publish <prompt> <version> --company <slug> [--live]` from `DATABASE_URL`: refuses without a won eval run on the company's live rubric version, writes the next library number with why and an evidence summary (no company, user or case data), rewrites the dump; verify pytest on a seeded test database: win → new row and dump diff shows one INSERT, no win → refused and file unchanged, `--live` changes the library default only
- [x] 4.1 `prompts.resolve()` reading the company's live pointer and the text from the library or `company_prompt_versions`, `@prompts.default` key registration (text never read at runtime), seeding the library's live version on first resolve (`seed` promotion), version id recorded on `model_calls`, keyframes and takes; verify pytest: resolve returns live, pinned version honoured, lineage keeps v5 after v6 goes live, a key missing from the library raises a clear error
- [x] 4.2 `packs.sync` job reading the library (on start and on digest change): creates missing `company_prompts` / `company_rubrics` rows pointing at the library's live versions and records one activity entry per company naming prompts with newer library versions; newer library versions are labelled candidate on read; verify pytest: new company gets the library's live version, a library file with v7 added shows v7 as candidate while v6 stays live, nothing is copied per company
- [x] 4.3 Library endpoints by key: list/filter, detail with library and company versions, diffs and stats (uses, approval from verdicts, last eval), new candidate version (label `6.1`), promote a company or library version (refused without a winning run on the current live rubric version; writes `prompt_promotions`), rollback, all logged with `activity.record`; verify pytest for each scenario in `specs/prompt-library`
- [x] 4.4 Web: `/library` and `/library/[id]` per screen 10 (versions rail, why, diff, numbers, Run eval, Make live, Roll back; buttons hidden without permission); verify Playwright: edit text → candidate appears; Make live is refused with the eval message until a win exists

## 5. Rejection patterns

- [x] 5.1 `flag_created` subscriber: resolve prompt, upsert cluster, set `cluster_id` and `prompt_version_id`; cluster list/detail with counts, 7-day share, examples (≤6), flags with links; verify pytest for same-cause grouping, no-prompt cluster, share computation
- [x] 5.2 `patterns.suggest` job (fake adapter, schema output, craft-index hits, unknown entry ids dropped) and candidate creation from a suggestion; derived stages and post-live count; verify pytest: suggestion cites a real entry, candidate links both ways, stage moves to live after promotion and counts flags after `live_at`
- [x] 5.3 Web: `/feedback` and `/feedback/[id]` per screen 13 (steps, examples, flags, suggestion with cited entries, proposed text, Create candidate); verify Playwright: suggest → create candidate → lands on the library page with the new candidate

## 6. Evals

- [x] 6.1 Rubric versions endpoints (library versions read-only, company versions with labels) and activation; `evals.score()` scoring service (schema output through the gateway with image attachments); switch automatic checks to the company's live rubric version; verify pytest: new check records v5 after activation while old results keep v4; recorded judge fixture gives the expected weighted score and pass
- [x] 6.2 Eval sets and cases: the company's own sets with "save as case" from an output (inputs + current human verdict), and library sets listed read-only and runnable; verify pytest for saving a rejected take's inputs, and that adding a case to a library set is refused
- [x] 6.3 Eval quote (generation estimates × 2 × cases + judge estimate) and run start requiring an approved quote for paid generation; verify pytest: paid run without approval → 409 naming the quote, local-only quote shows GPU time and starts after yes
- [x] 6.4 `evals.run` job: both variants per case through the normal generation path (mock provider), scoring, `eval_results`, means, passes, `won` rule, trace and usage; verify pytest: higher mean but fewer passes → lost; win enables promotion in 4.3
- [x] 6.5 Judge agreement per rubric (check result vs current human verdict); verify pytest 41 of 50 → 82%
- [x] 6.6 Web: `/evals` per screen 12 (runs with criterion bars, cost, status; rubrics with criteria, weights, agreement; quote dialog before a run; "Save as test case" on the take page); verify Playwright: run an eval on the mock provider from a candidate and see the result

## 7. Model recommendations

- [x] 7.1 Scenario derivation from shot-list fields via the `scenarios` pack, ranking query (benchmark prior, team rating, `w = max(0.3, 1 - votes/150)`, approval, cost, time), filtering by enabled models and licence fit with skip reasons; verify pytest: no votes → blended = benchmark, 150 votes → 30/70, research-only model skipped for client work with reason, query under 200 ms on 10k seeded verdicts
- [x] 7.2 `/model-picks` and `/model-picks/for-shot/{id}` endpoints, `/models` page per screen 11 with formula, and "Model pick for this shot" on the take page; verify Playwright switches scenario and sees the suggested row

## 8. Integration

- [x] 8.1 Loop end to end on the mock provider and fake adapter: generate takes → reject three for "looks at the lens" → cluster appears → suggest → candidate → eval (wins) → promote → new take records the new version → model pick rating moved; verify one pytest scenario and one Playwright run pass with no real model call
- [x] 8.2 Document packs (format, kinds, tests, how to add one) in `packs/README.md` and the learning modules in `docs/technical.md`; verify the documented pack test command runs as written
- [x] 8.3 `library/README.md`: what the file holds, the diff driver and `make setup`, resolving conflicts in `library.sql`, import and publish commands, and the review rule (append-only); verify the documented commands run as written in a pytest like 8.2's

## Workflow follow-up

- Archive the change after verification.

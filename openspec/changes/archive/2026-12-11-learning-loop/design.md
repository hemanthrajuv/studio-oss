# Design

## Context

Foundations gives jobs, `model_calls` and RLS; people-and-roles gives `register()`, `Principal` and
`usage_events`; generation-core gives `generation_runs`, keyframes with lineage (a reserved
`prompt_version_id`), quotes, model settings and licences, and `preset_entries` read from a tiny
`packs/camera-basics`; review-and-approval gives `review_verdicts`, `review_flags` (with `prompt_version_id`
and `cluster_id` columns reserved), `auto_checks` with a built-in rubric file, and the hooks
`verdict_recorded` / `flag_created`. See proposal.md for why; specs/ define behaviour.

## Goals / Non-Goals

**Goals:** one tracer every job path uses without handler changes; prompts resolved through one function so
recording the version is automatic; packs as the only source of shipped craft content and the library file
as the only source of shipped prompts, rubrics and eval cases; scoring logic shared by eval runs, automatic
checks and workflow judges.

**Non-Goals:** OpenTelemetry export, trace replay, statistical significance testing in evals (the winning
rule is deliberately simple and visible), learned clustering of free-text notes.

## Decisions

### Tables (one migration; tenant tables carry company_id + RLS)
| Table | Tenant | Columns |
|---|---|---|
| `traces` | yes | id, project_id, job_id unique, kind, title, workflow, status, started_at, ended_at, duration_ms, cost_usd, subject_kind, subject_id |
| `trace_spans` | yes | id, trace_id, parent_id, kind (`llm`,`generation`,`judge`,`human`,`step`), name, started_at, duration_ms, model, prompt_version_id, tokens_in, tokens_out, cost_usd, input_excerpt, output_excerpt, payload_asset_id, refs jsonb, error, flag |
| `company_prompts` | yes | company_id, prompt_key (a library key), live_version_id uuid, live_origin (`library`,`company`), live_at, live_by. Unique (company_id, prompt_key) |
| `company_prompt_versions` | yes | id uuid, prompt_key, base_version_id uuid, label (`6.1`: base library number + company sequence), text, variables text[], status (`candidate`,`retired`), why, source (`person`,`cluster`), source_ref, created_by, created_at. Text immutable (trigger) |
| `prompt_promotions` | yes, append-only | id, prompt_key, from_version_id, to_version_id, kind (`seed`,`promote`,`rollback`), evidence jsonb (`eval_run_id`; later `arena_pool_id`), by, at |
| `rejection_clusters` | yes | id, reason_code, prompt_key null, stage, suggestion, proposed_text, suggestion_entry_ids text[], candidate_version_id, live_at, first_flag_at, last_flag_at. Unique (reason_code, prompt_key) |
| `company_rubrics`, `company_rubric_versions` | yes | live pointer per rubric key as for prompts; company version: id uuid, rubric_key, base_version_id, label, criteria jsonb (`key, name, how, weight, critical, new`), pass_threshold, why, created_by |
| `eval_sets`, `eval_cases` | yes | the company's own sets: set: name, prompt_key; case: inputs jsonb, human_verdict, from_subject_kind, from_subject_id. Shipped sets are read from the library |
| `eval_runs` | yes | prompt_key, candidate_version_id, live_version_id, rubric_version_id, eval_set_ref (`lib:<key>` or uuid), case_ids text[], quote_id, status, candidate_mean, live_mean, candidate_passed, live_passed, cases, won bool, cost_usd, job_id, trace_id |
| `eval_results` | yes | run_id, case_id, variant (`candidate`,`live`), output_ref jsonb, score, passed, criteria jsonb |
| `pack_entries` | no (instance-wide, read-only to `studio_app`) | pack, pack_version, entry_id, kind, title, body jsonb, sources jsonb, licence, search tsvector, file_sha256 |
| `packs_installed` | no | name, version, licence, path, digest, status (`ok`,`invalid`), error, loaded_at |

Version ids are uuids shared by library rows and company rows (no foreign key: library rows are not in
Postgres; the library is append-only, so an id never dangles). Added columns: `model_calls.prompt_version_id`; generation-core's reserved `keyframes.prompt_version_id`
and takes-and-edits' take lineage are filled by the resolver below; `review_flags.prompt_version_id` and
`cluster_id` are filled at flag time.

### Tracer
`studio.traces.tracer` is a context-local recorder. The job runner opens a trace when a job is claimed (one
per job, unique `job_id`) and closes it with the job state; `span(kind, name, **attrs)` is a context manager.
The model gateway opens an `llm` span around each call (model, tokens, cost, prompt version, excerpts); the
generation run code opens a `generation` span; the auto-check judge a `judge` span. On `verdict_recorded`,
a `human` span is appended to the subject's trace, and on rejection or a failed check the producing span's
`flag` is set. Excerpts are capped at 8 KB; longer payloads go to the object store as a private asset
fetched by `GET /traces/{id}/spans/{sid}/payload`. A redaction filter drops keys named like secrets and
known credential patterns before writing. *Alternative:* OpenTelemetry spans as the store. Rejected for the
product view: we need tenant-scoped rows with cost and prompt version; OTel export can read these later.

### Prompt resolution
`prompts.resolve(key, *, scenario=None, model_family=None, pin=None) -> ResolvedPrompt(text, version_id)`
returns the company's live (or pinned) version: `company_prompts.live_version_id`, whose text comes from the
library (read-only, cached in memory by file digest) or from `company_prompt_versions`. Callers pass
`version_id` to the gateway / generation run, which records it. A company with no row for a key gets the
library's live version as its live version on first resolve (a `seed` promotion row). Feature code declares
new keys with `@prompts.default(key, text, scenario, models)`; the text is authoring input only:
`python -m studio.library import-defaults` copies a new key into the library as v1, `resolve` never reads code
text, and `library check` fails when a registered key has no library row. Workflows pin versions through
`pin`. *Alternative:* store prompts only in packs. Rejected: companies must be able to improve their own
prompts without forking files.

### Shipped library (SQLite in git)
Owner's defaults (2026-12-11), recorded as decisions the owner can overrule:
- **File.** `library/library.sqlite` holds the shipped `prompts` (key, title, scenario_key, model_families,
  source_entry_id), `prompt_versions` (id uuid, prompt_key, number, text, variables, status
  `live|candidate|retired`, why, source `person|pack|company`, source_ref, evidence JSON, created_at,
  created_by), `rubrics`, `rubric_versions` (criteria JSON, pass_threshold, status), `eval_sets` and
  `eval_cases` (inputs JSON, expected verdict, media paths under `library/media/`), plus `meta`
  (schema_version, `user_version`). Plain tables, JSON as sorted-key text, no triggers or blobs, one live
  version per key. Library status is the default for new companies; each company's own labels are derived.
- **Readable diffs.** `.gitattributes` sets `library/*.sqlite diff=sqlite3 merge=binary`; `make setup` runs
  `git config diff.sqlite3.textconv scripts/sqlite-textconv`, a two-line script doing `sqlite3 -readonly "$1"
  .dump` (git appends the path last, so the owner's `sqlite3 $1 .dump` needs the wrapper), so local
  `git diff` and `git log -p` show SQL. Hosted review pages (GitHub) ignore textconv and would show "binary file", so the
  tool also writes `library/library.sql`, a canonical dump (rows sorted by key and number, one INSERT per
  row); that text file is what reviewers read and where merge conflicts are resolved.
- **Check.** `python -m studio.library check [--base <ref>]` (in `make test`, and CI once
  open-source-release adds it) rebuilds a fresh file from `library.sql`, then fails on drift (canonical dump
  of the committed file differs from `library.sql`) or a dirty file (extra tables, indexes or triggers, a
  wrong `user_version`, free pages, a `-wal`/`-journal` companion, failed `integrity_check`). With `--base`
  it also fails when an existing version's text, variables or criteria changed or a row was deleted (only
  `status` may change). It also fails when a repository pack's prompt or rubric matches no library version,
  or a registered prompt key has no library row.
- **Tenant state stays in Postgres**: `company_prompts`, `company_prompt_versions`, `prompt_promotions`,
  rubric equivalents, the company's own eval sets, uses (`model_calls`), verdicts and eval runs.
- **Publish.** `python -m studio.library publish <prompt> <version> --company <slug> [--live]` reads the
  version from the Studio database in `DATABASE_URL` (the maintainer's own instance), refuses unless it has
  promotion evidence (a won eval run on the company's live rubric version), and writes it as the next library
  number with `source=company`, its why and an evidence summary (means, passes, cases, rubric version; no
  company names, users or case inputs), then rewrites `library.sql`. `--live` makes it the library default
  for new companies; existing companies see it as a candidate. The maintainer commits both files; review and
  merge are ordinary git. The app opens the file read-only (`mode=ro`) and never writes it.
- **Imports.** `import-packs [packs/]` adds a new library version for each repository pack prompt or rubric
  whose text differs from the key's newest library version (`source=pack`, `source_ref=<pack>@<version>:
  <entry>`); `import-defaults` adds v1 for new code-registered keys. Both rewrite the dump.
- **packs.sync reads the library.** On start and when the library digest changes, `packs.sync` makes sure
  every company has `company_prompts` and `company_rubrics` rows (live = the library's live version), and
  records an activity entry per company naming prompts with a newer library version. Newer library versions
  are candidates by derivation (shown on read), so nothing is copied per company.
- *Alternatives:* (a) Postgres as the source with a seed migration per prompt change. Rejected by the owner:
  prompts would change without code review. (b) The YAML packs as the only source. Rejected: versions,
  status and evidence are relational, and a pack file per version would sprawl. (c) Commit only the dump.
  Kept as the fallback if the binary file causes trouble: the runtime could build the file at image build.

### Clustering and suggestions
On `flag_created`: look up the flag's prompt version → prompt, upsert the cluster by
(reason_code, prompt_key), set `flag.cluster_id`, bump `last_flag_at`. Counts and the 7-day share are SQL
over `review_flags`. `POST /feedback/clusters/{id}/suggest` enqueues `patterns.suggest` (llm pool): the
model gets the live prompt text, up to 20 flag notes, and the top craft-index hits for the reason, and
returns `{explanation, proposed_text, entry_ids}` by schema; unknown entry ids are dropped. Creating the
candidate inserts a `company_prompt_versions` row (`source=cluster`). Stage is derived: candidate created → its eval
runs (evaluated) → promoted (live, `live_at`).

### Scoring service and eval runs
`evals.score(subject_or_media, rubric_version) -> Score` is the judge used by eval runs, automatic checks
(replacing review's built-in rubric file with the company's live rubric version for `applies_to`) and the
workflows change. Eval run flow: `POST /evals/quote` sums generation estimates (cost-quotes) for 2 × cases
plus a fixed judge estimate per output and returns a quote; `POST /evals/runs {quote_id,…}` requires the
quote approved when it has paid generation (`generation.run`), snapshots `case_ids`, and enqueues
`evals.run`. The job renders both versions per case, generates through the normal generation path (traced,
`usage_events` written), scores each output, writes `eval_results`, then computes means, passes and `won`
(candidate mean > live mean and candidate passed ≥ live passed). LLM-only prompts skip generation and score
the text output. Agreement per rubric: SQL join of `auto_checks.passed` with the current human verdict.
*Alternative:* promptfoo or DeepEval. Rejected: they would need our providers, quotes and tenancy wired into
a second runtime; pack tests in CI cover the "eval in CI" need with the fake adapter.

### Model recommendations
Scenario of an output = its shot's scenario key, derived from the shot list (size and subject) by the
mapping in the `scenarios` pack. Computed on read: benchmark prior from `pack_entries` of kind `benchmark`
(normalised 0..1 per scenario and model); team rating = approvals / verdicts over current verdicts joined to
outputs by model and scenario; `w = max(0.3, 1 - votes/150)`; blended = bench·w + team·(1-w); cost and time
averages from `generation_runs`. Filter by model-settings (enabled) and model-licences (fits project use);
skipped models carry the reason. *Alternative:* a materialised table. Rejected for now: the volumes are small;
a test bounds the query time on 10k verdicts.

### Content packs
Layout: `packs/<name>/pack.yaml` (name, version, licence, description, maintainers) and
`packs/<name>/entries/*.yaml|*.md` (Markdown with YAML front matter); `packs/<name>/tests/*.yaml` hold
declarative checks (render a prompt with sample variables and expect phrases; rubric weights sum to 1; preset
phrase contains no brand names). Kinds: `preset` (group, label, phrase, why), `rubric`, `prompt` (key,
scenario, model_families, text, variables, samples), `scenario` (key, label, match rules), `benchmark`
(scenario, model, score, benchmark name), `note`. A Pydantic schema per kind validates entries.
Loader: at API start and on `POST /packs/reload` (owner) or file digest change in dev, `studio.packs.load()`
validates each pack, rebuilds `pack_entries` and `packs_installed` in one transaction (owner role), fills
generation-core's `preset_entries` from `preset` entries (the loader becomes their only writer), then enqueues
`packs.sync`, which reads prompts and rubrics from the library file, not from packs (see Shipped library). Search uses Postgres full-text (`tsvector`, `websearch_to_tsquery`). *Alternative:* a SQLite
`craft.db` as in the brainstorm. Rejected: one database is simpler to run and back up; the index is still
rebuilt from files only.

### Endpoints (under `/api`) and permissions
Registered permissions: `traces.view` (all roles but client), `prompts.edit` (owner, producer, director),
`prompts.promote` (owner, director), `evals.manage` (owner, director), `evals.run` (owner, producer,
director; paid runs also need `generation.run` and an approved quote). Reading the library, clusters, rubrics
and model picks uses `projects.view`-level membership without client (`learning.view`: all roles but client).
| Method, path | Permission |
|---|---|
| GET `/traces?project&status&kind`; GET `/traces/{id}`; GET `/traces/{id}/spans/{sid}/payload`; GET `/jobs/{id}/trace` | `traces.view` |
| GET `/prompts?scenario&model`; GET `/prompts/{key}` (library and company versions, diffs, stats) | `learning.view` |
| POST `/prompts/{key}/versions` | `prompts.edit` |
| POST `/prompts/{key}/versions/{version_id}/promote`; POST `/prompts/{key}/rollback` | `prompts.promote` |
| GET `/feedback/clusters`; GET `/feedback/clusters/{id}` | `learning.view` |
| POST `/feedback/clusters/{id}/suggest`; POST `/feedback/clusters/{id}/candidate` | `prompts.edit` |
| GET `/rubrics`; GET `/rubrics/{key}` (library and company versions, agreement) | `learning.view` |
| POST `/rubrics/{key}/versions`; POST `/rubrics/{key}/versions/{version_id}/activate`; GET, POST `/eval-sets` (GET lists library sets too); POST `/eval-sets/{id}/cases` (company sets only) | `evals.manage` |
| POST `/evals/quote`; POST `/evals/runs`; GET `/evals/runs`; GET `/evals/runs/{id}` | `evals.run` (GET: `learning.view`) |
| GET `/model-picks?scenario`; GET `/model-picks/for-shot/{shot_id}` | `learning.view` |
| GET `/packs`; GET `/packs/{name}/entries/{entry_id}`; GET `/packs/search?q&kind` | signed in |
| POST `/packs/reload` | `workspace.manage` (owner) |

Rubric versions are activated by a lead directly (no eval needed for rubrics; the activation is logged).

### Screens (layouts from studio-design screens 10–14)
- Prompt library `/library` (filters by scenario, list with live/candidate pills, uses, approval) and prompt
  page `/library/[id]` (versions rail, text, why, diff, score/approval/uses, Run eval, Make live, Roll back).
- Model picks `/models` (scenario filters, ranking table with meters, formula).
- Evals & rubrics `/evals` (runs with per-criterion bars and cost; rubrics with criteria, weights, agreement;
  eval sets with "save as case" entry from the take page).
- Feedback `/feedback` (clusters with counts) and `/feedback/[id]` (stage steps, examples, flags, suggestion,
  proposed text, Create candidate).
- Traces `/traces` and `/traces/[id]` (waterfall by kind colour, flagged spans, span panel, Copy as JSON).
- Pack entry `/packs/[pack]/[entry]`. Take page gains "Open the full trace" and "Model pick for this shot".
- Solo makers see all of these (they are the lead); clients see none of them in navigation.

## Risks / Trade-offs

- [Tracer misses a path (a handler calls a provider directly)] → spans are opened in the gateway and the
  generation run function, the only two paths; a test runs every registered job kind with fakes and asserts a
  trace with at least one span.
- [Simple winning rule promotes noise on small sets] → eval sets below 10 cases show a warning; promotion
  still needs a person.
- [Pack update silently changes behaviour] → pack texts enter as candidates when a live version exists.
- [Benchmark priors are stale or wrong] → each benchmark entry cites its source and date; team ratings take
  over with votes.
- [Large traces slow the page] → spans paginate beyond 500; payloads load on demand.
- [Binary library file conflicts when two pull requests publish] → resolve the conflict in `library.sql` and
  run `python -m studio.library build` to regenerate the file; the check proves they agree.
- [A self-hoster's own packs carry prompts] → they run the same `import-packs` on their copy of the library
  file; until then their pack prompts are indexed for search but not used.
- [Library and company version numbers collide] → company versions carry labels like `6.1` (library base 6,
  first company edit), so library v7 never clashes.
- [Clusters fragment when prompts are retired] → clusters key on prompt id, not version, so all versions of a
  prompt share a cluster; the page splits counts before and after `live_at`.

## Migration Plan

Additive migration; backfill `traces` is not attempted for jobs run before this change (they show "no
trace"). On deploy the pack loader runs and `packs.sync` seeds every company from the library file. Review's
built-in rubric file is imported once into the library (via the `composition-rubric` pack and
`import-packs`) as v1 so existing check results keep their rubric key. Rollback:
drop the new tables and columns; review falls back to its rubric file.

## Implementation notes

- **Pack format (2.1, `studio/packs/schema.py`, `validator.py`).** Entries live in `entries/**` by default;
  a manifest may instead list its entry files with `files:` (paths relative to the pack), which is how the
  development-stages packs keep their files at the pack root. A YAML file holds one entry or
  `entries: [...]`; a Markdown file is YAML front matter plus a body that becomes `text` (kinds `note` and
  `prompt` only). Unknown fields are refused. A source is `{title, url?, note?, accessed?}` or a bare string
  (a citation with no link); an unquoted YAML citation containing ": " parses as a one-key mapping and is
  read back as the string. Prompt templates use `{{name}}` placeholders, and the declared `variables` must
  equal the placeholders in the text. Rubric criteria accept `key` or `id`, and the rubric accepts
  `pass_threshold` or `pass_mark`, so both the story rubric and the review rubrics fit one schema; any of
  `question`, `how`, `guidance` describes a criterion. Scenario `match` maps shot-plan fields (`size`,
  `angle`, `lens_mm`, `move`, `seconds`, `people`, `has_text`, `output`) to allowed values or a
  `{min, max}` range; one scenario is `default: true`. Benchmarks carry `scenario, model, benchmark, metric,
  score, date` (raw score; normalising per scenario is 7.1's job).
- **Weights summing to one is a pack test, not a format rule.** The story rubric's weights (1.5 and 1)
  are relative (weighted mean), so `rubric_weights_sum_to_one` is declared per pack in `tests/*.yaml`;
  `composition-rubric` declares it.
- **Development-stages packs adjusted minimally**: `pack.yaml` gains `name: <slug>` and its old display
  `name:` became `title:` (`id` is kept and must equal `name`, since `studio.writing.packs` reads it);
  `rubric.yaml` gains `kind: rubric`, `title`, `sources`; each `story-craft/*.md` gains `id`, `kind: note`,
  `title`, `sources` in its front matter (the writing loader strips front matter, so prompts are unchanged).
- **Pack tests (2.2, `checks.py`)**: rules `rubric_weights_sum_to_one`, `rubric_criteria`,
  `prompt_renders`, `no_brand_names`, `max_words`, `benchmarks_reference_scenarios`,
  `one_default_scenario`, `sources_have_urls`; failures read `FAIL <pack>: <entry>: rule <rule>: <why>`.
  `run()` holds `STUDIO_ENV=test` and `STUDIO_LLM_ADAPTER=fake` for its duration, so any model call inside a
  rule gets the fake adapter. `python -m studio.packs index` prints the `packs_installed` / `pack_entries`
  rows (with `search_text` for the tsvector) that the 2.3 loader writes; `audit` is the licence and source
  check over the raw files. CI: the repo has no CI workflow yet, so the pack test over `packs/` runs as a
  pytest (`tests/test_packs_checks.py::test_repo_packs_pass_as_documented`) inside `make test`.
- **Starter packs (2.5).** `camera-presets` (10 sizes, 5 angles, 5 lenses as field of view with `lens_mm`
  match, 9 moves), `lighting-presets` (15 light chips), `composition-rubric` (`keyframe-basics`: gaze,
  identity, outfit, prop_count, scale; `take-basics`: the same plus morph; gaze, identity and morph are
  critical; weights sum to 1; plus composition notes), `model-templates` (keyframe still, edit and two-shot,
  take image-to-video and text-to-video, plus prompting notes), `scenarios` (8 scenarios with match rules
  and priorities, `general` the default, and benchmark priors). Every entry cites at least one public page
  opened on 2026-12-10 (`studio.packs audit --require-urls`); `craft/house-lessons.md` is cited as an extra
  source where a rule comes from it. `packs/camera-basics` never landed (generation-core has not shipped
  it), so there was nothing to fold in; `camera-presets` covers its planned groups. review-and-approval's
  built-in rubric file (its 7.2) should use these criterion keys.
- **Benchmark priors** are each model's overall Elo from Artificial Analysis' text-to-image and
  image-to-video arenas (read from the page data on 2026-12-10), all under scenario `general`. No public
  board scores current models per kind of shot (VBench's per-dimension scores cover only 2024-25 models), so
  the contract for 7.1 is: a model's prior for a scenario is its benchmark for that scenario if the packs
  have one, else its `general` benchmark; normalise within one benchmark only (image and video arenas have
  different anchors). Catalogue models not on those boards (`seedance-2.0-fast`, `grok-imagine-2.1`) have
  no prior; 7.1 decides their neutral start.
- **Library file (4.5–4.7, `studio/library/`).** `library.sql` is never executed: `sqltext.parse` is a small
  tokenizer that accepts only `PRAGMA user_version=N`, the tool's own DDL and `INSERT`s of literals (quoted
  strings with `''`, numbers, NULL) and names the line of anything else. The runtime opens the file with URI
  `mode=ro&immutable=1` plus an SQLite authorizer that allows reads only, and caches the parsed library by
  size and mtime, then sha256. `build` skips the write when the rows are unchanged, so the committed binary
  does not churn. Rubric criteria are stored as sorted-key JSON of the pack schema (`exclude_none`), and a
  rubric's library key is its pack entry id. `check` names rows (`prompt_versions cards.shot v2`) for drift
  and append-only failures; `--base` reads `git show <ref>:library/library.sql` (an empty base when the file
  did not exist there).
- **Migration 0009_1.** Promotion columns are `promoted_by` and `promoted_at` (not `by`/`at`). The app role
  may update only `status` on `company_prompt_versions`; the immutable-text trigger also stops the owner.
  `pack_entries` and `packs_installed` are written by the owner role only.
- **Activity for prompts.** The activity log is per project (`activity.project_id` is not null) and prompts
  belong to the company, so 4.2 and 4.3 do not call `activity.record`: the prompt's history is
  `prompt_promotions` (seed, promote, rollback, with who, when and evidence) plus the company versions'
  `created_by`/`created_at`, returned as `history` by `GET /prompts/{key}`; 4.2's library notice is a
  notification (kind `library_update`, link `/library`) to each person who may promote, deduplicated by text.
- **Labels and candidates (4.2, 4.3).** Library versions are never copied per company. A library version is
  live when the company's pointer names it, a candidate when its number is above the library number the
  company runs or built on (the head of a company label: `6.1` → 6), else retired. A new company version takes
  `<base library number>.<next sequence>` from the version it was edited from (default: live); identical text
  is refused. Promotion needs a `done`, `won` eval run of that candidate against the current live version
  whose rubric version is the company's live one for that rubric key (`company_rubrics`, else the library's
  live); otherwise 409 `eval_required` or `eval_stale_rubric`. Rollback returns to the `from` version of the
  latest non-seed promotion. Uses count `model_calls`, `keyframes` and `takes` by `prompt_version_id`;
  approval uses each output's current review verdict.
- **Recording points (4.1).** Generation assembles keyframe prompts from parts, not from a library template,
  so no library key is used there yet. `gateway.complete(prompt_version_id=...)` records the version on
  `model_calls`, and `prompts.stamp(db, "keyframe"|"take", id, p)` on the output; generation and takes call
  `resolve`/`stamp` when they adopt a library key. Since agent-security, a gateway call needs an agent policy
  (tests pass `agent="demo"`).
- **Preset loader (2.3).** The learning loader writes generation's preset rows from valid packs after
  `generation/setup.py`'s `presets.sync()`, so it wins; generation can drop its own call. `/health` reports
  `packs` (name → ok or the error). `packs.sync` is not queued automatically under `STUDIO_ENV=test`.
- **Trace scoping (security review).** `/traces` lists only projects the caller can view (project role,
  else workspace role; clients only with a project role); project-less traces need a workspace role with
  `traces.view`; `?project=` runs `load_project` first (404 before 403). 3.3's detail, payload and
  `/jobs/{id}/trace` must reuse `visible_projects`/`scope`.
- **Publish (4.8).** Workspaces have no slug, so `--company` takes the workspace id or its exact name (refused
  when two share it). The evidence summary is `won, beat, rubric, means, passes, cases`; the eval set
  reference is left out because a company's own set name is company data. `source_ref` is
  `company version <label>`.
- **Web routes (2.6, 4.4, session lsweb).** `/library` was already preproduction's asset library, so the
  prompt library lives at `/prompts` and `/prompts/[key]` (matching its API), with a "Prompt library" link in
  the workspace rail for people holding `learning.view` (never clients). The pack entry page is
  `/packs/[pack]/[entry]`, and `/packs` is the craft-index search that opens it (kind filters, installed packs
  with their status). Screen 10's "Run eval" asks `POST /evals/quote` for the candidate; until 6.3 lands it says
  "Eval runs are not available on this server yet" (6.6 owns the run and its quote dialog). "Make live" shows for
  candidates to people with `prompts.promote` and shows the API's refusal text inline; "Roll back" shows on the
  live version once a promote or rollback exists; "Edit as a new version" posts a candidate from the shown
  version (`prompts.edit`). The 4.4 e2e seeds the won eval run through the database until 6.4 exists.

- **Trace id = job id (3.1, 3.2).** A job's trace row takes the job's id, so `/jobs/{id}/trace`, an output's
  lineage `trace_id` (its generation run's job) and `eval_runs.trace_id` need no lookup table. `GET /traces`
  returns `{traces, totals}` (count, failed, cost, duration over the filter) rather than a bare list.
- **Handler registration (5.2, 6.4).** `patterns.suggest` and `evals.run` register when `studio.learning.sync`
  is imported (it imports `patterns` and `evalruns`), not from `studio/jobs/registry.py`, which another change
  edits; the effect is the same (the worker imports `sync`).
- **Rubric versions (6.1).** Company rubric versions are labelled with whole numbers (`2`, `3`, ...) after the
  library's highest, because `auto_checks.rubric_version` is an integer. Automatic checks keep review's
  built-in `review/rubrics.yaml` until the company activates a version of its own; review's built-in criteria
  (`props`, threshold 0.75) differ from the library's (`prop_count`, 0.7), and switching every company to the
  library version silently would change existing review results. A check records the version it ran with,
  and re-judging an old check uses that version (`checks.rubric_at`), so old results keep their number.
- **Eval runs (6.3, 6.4).** The quote is a normal generation quote (`purpose="eval_run"`, never auto-run):
  one run per case and variant through `quotes.create`, plus a judge estimate of $0.01 per output shown beside
  it. `POST /evals/runs` accepts a quote with no money on it for the caller (the "yes"); a paid quote must be
  accepted through `POST /quotes/{id}/accept` first, else 409 `quote_required` naming it. `eval_results` is
  append-only for the app role, so `evals.run` inserts each result once, scored, reading the outputs from the
  generation runs (their `target` and media ids); a retried job skips results already written. Not yet done:
  prompts that make text (the design's "LLM-only prompts score the text output") are refused at quote time
  with `text_prompt`, and a generation that fails leaves its eval run `running` (no partial scoring).
- **Model picks (7.1).** A shot's cast count is its beat's characters (`shot_refs.beat_cast`). Benchmarks are
  normalised min..max within one benchmark (image and video arenas differ), and a model is matched to a
  benchmark entry by the part of its id after the provider (`fal:nano-banana-2.1` → `nano-banana-2.1`), first
  for the scenario, then `general`. With no project, licences are not judged; with one, the first licence
  warning is the skip reason. Ties sort by cost.
- **What crosses projects (security review, 5.2, 6.2, 7.1).** Text, inputs and verdicts reach a reader only from
  projects where their role holds `learning.view`; counts and rates may span the workspace.
  - Cluster detail lists only visible flags and notes.
  - `patterns.suggest` gives the model notes only from the asker's visible projects, and the job's result
    records which projects those notes came from. A reader sees the suggestion's text only if they may see all
    of those projects; otherwise they see `{"hidden": true}`. In that case a candidate can't be made from it
    (`suggestion_hidden`), only from text they write themselves.
  - An eval case saved from an output is shown, counted and run only for people who may see that output's
    project; hand-typed cases belong to the workspace's set.
  - Model picks stay workspace-wide by design (the spec's team rating is "the team's verdicts"). The response
    carries only per-model aggregates (votes, rates, averages), never output ids, projects, shots or notes.
  - An eval run's results belong to the run's project: the person who starts it chooses that project, and the
    run uses only the cases that person may see.
- **Hooks for evals-and-arena.**
  - `library_service.PROMOTE_CHECKS` and `PROMOTE_EVIDENCE`: promotion checks after a winning run, and other
    evidence (the arena) when there is no winning run.
  - `evals.SCORE_HOOKS`: called after each successful score with (company, rubric, model).
  - `model_picks.TEAM_RATING_HOOKS`: the first dict returned replaces the team rating and adds an `arena` field
    to the row.
  - Clusters count "both bad" arena votes from the `arena_cluster_votes` view alongside review flags, both
    limited to the reader's visible projects. An arena-only cluster still lists (stage `flagged`; stages are
    derived, there is no stage column). Arena examples are battle links with no voter or note, and votes make
    no review flags.
- **Variant and monitor runs (evals-and-arena) go through `/evals/quote` and `/evals/runs`.** The hooks are:
  - `POST /evals/quote` with `variants` → `evalruns.VARIANT_QUOTE[0]`; without the hook the server answers 422
    `variants_unavailable`. A compare quote needs `candidate_version_id` (422 `candidate_required`).
  - `POST /evals/runs` checks the quote's project is visible first, then hands other quote purposes to
    `START_BY_PURPOSE`.
  - Run reads scope by the run row's project first, then render non-`compare` modes with `RUN_OUT_BY_MODE`.
- **Learning screens on the web (3.4, 5.3, 6.6, 7.2 web; st-llweb).**
  - Routes follow the existing app: the library is `/prompts` (not `/library`); the rail shows Models, Evals &
    rubrics and Feedback under `learning.view` and Traces under `traces.view`, so clients see none of them, and
    a guest is sent to sign in. Each page also says "… is for the production team." on a 403.
  - Trace links come from three places: a flag's `trace_id` on the review history ("Open the full trace"), the
    cluster page's flag list, and the take page (`trace_id` on take lineage, ll2 e1790b8). `/traces/[id]`
    opens on `?span=` if given, else on the first flagged span.
  - "Run eval" on a prompt version no longer quotes in place: it opens `/evals?prompt=&candidate=` with the run
    dialog filled in, where the producer picks the eval set and project, sees the quote, approves a paid quote
    through the shared quote dialog, and starts the run. "Create candidate and test it" on a cluster lands on
    `/prompts/{key}?v={version_id}` with the new candidate selected.
  - Rubric weights are shown as each criterion's share of the rubric's total, since the story rubric uses
    relative weights (1.5, 1).
  - `GET /eval-sets` and `GET /eval-sets/{ref}` need `evals.run` (owner, producer, director), so a producer can
    pick a set in the run dialog; creating sets and adding cases still need `evals.manage`. Cases stay limited
    to the reader's visible projects.
  - The e2e (`apps/web/e2e/learning-loop-web.spec.ts`) stamps `prompt_version_id` on keyframes, because
    generation does not record the library prompt yet, so clusters would otherwise have no prompt key. It needs
    the worker with `STUDIO_FAKE_REPLIES` from `e2e/fixtures/llweb-replies.json` (patterns.suggest; the fake
    adapter now answers evals.score by default, like review.judge)
    and `STUDIO_AUTOCHECK_DEFAULT=on` for the take-page case.
- **The loop end to end (8.1).** `tests/test_learning_loop.py` runs the loop through the routes and workers
  on the mock provider and the fake adapter: generate, reject, cluster, suggest, candidate, eval (won),
  promote, new output, model pick.
  - Generation does not resolve a library key yet ("Recording points (4.1)"). The test's `_generate` makes
    the two calls generation will make when it adopts `keyframe.still` (`prompts.resolve`, `prompts.stamp`),
    so "a new output records the new version" is shown through the resolver, not through generation code.
  - Keyframes stand in for "takes": evals run on image prompts, and the take side shares the same stamp,
    lineage and verdict path (`test_learning_links` covers a take's lineage prompt).
  - Keyframe and take lineage carry `prompt_key` and `prompt_version_label` (`links.prompt_of`), null for
    guests and for outputs no library prompt made.
  - File replies for the fake adapter (`STUDIO_FAKE_REPLIES`) can answer by content: a feature's
    `when: [{prompt_contains, text|data|error}]` picks the first entry whose phrase is in the request. The
    e2e worker uses it so the judge scores the candidate above live.
  - Proof that no real model ran: every `model_calls` row matches a call the fake adapter received, and every
    generation run's provider is `mock`.
- **Docs (8.2, 8.3).** `packs/README.md`, `library/README.md` and the learning section of `docs/technical.md`.
  `tests/test_learning_docs.py` reads the commands from the READMEs' code blocks and runs them: the pack
  commands as written, the library's writing commands against a temporary copy (`--dir`), `check` as written,
  `publish` up to its refusal (a full publish is `test_library_publish`), and `make -n setup` plus the textconv.
  - The Playwright half is st-llweb's `learning-loop-web.spec.ts` test 1 (d1c2896), run against b9c408f with
    the fake adapter's file replies and the mock provider. It goes from the rejections to a new keyframe whose
    lineage names `keyframe.still v1.1`, and mock:image's approval moving from 0% to 25% on `/models`.
- **Test order and the craft index.** `library check` imports every module (prompt discovery), the app with it,
  and the app loads the packs at import, into the schema that the session's `database` fixture then rebuilds.
  A test run in which such a test comes first (`test_evals_library` before `test_learning_clusters`, as in
  `make test`) left `pack_entries` empty. Tests that need the craft index now call
  `packs_loader.load(enqueue_sync=False)` themselves.

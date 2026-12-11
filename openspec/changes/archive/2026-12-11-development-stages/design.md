# Design

## Context

The prototype's writing works and is the reference: `prototype/server/briefs.py` holds the craft (system
prompt, premise shape, Fountain rules, revision instruction, critique shape, facts rule, notes block) and
`prototype/server/films.py` holds the rules (append-only versions, `based_on`, approval of a specific
version, notes pinned to versions and marked done by the next one, one round counter across drafts and
critiques, WGA revision colours, facts as `decided`/`true`/`open` deduplicated by text, and the derived
status `working`/`empty`/`stale`/`approved`/`review`). This change ports both onto foundations,
people-and-roles and projects-and-board. Motivation: proposal.md. Behaviour: `specs/`.

## Goals / Non-Goals

**Goals:** port the brief texts word for word where they still apply; one versioned-document engine
that later stages can reuse; every model output traceable to its rendered prompt, brief versions, model,
inputs and cost; the same endpoints serve buttons, copilot and MCP.

**Non-Goals:** prompt A/B and promotion (learning-loop); a general pack loader (learning-loop); live
co-editing; PDF screenplay export (later, from Fountain).

## Decisions

### Port map (briefs.py → files)
| Prototype | New home | Change |
|---|---|---|
| `system()` house rules ("You are the writing department...", specific, choose and say, plain English) | `studio/writing/briefs/system.md` | word for word; "one filmmaker" becomes "one filmmaker or a small team" |
| `film["brief"]` standing brief | `writing_settings.brief` | included as before |
| `facts_block()` labels (TRUE / DECIDED / OPEN ON PURPOSE) | `briefs/facts.md` | word for word |
| `FACTS_RULE` (`=== FACTS ===`, ≤10, kinds, skip known) | `briefs/facts_rule.md` | word for word; parser `split_facts` ported |
| `_notes()` ("These notes come first. Address every one of them.") | `briefs/notes.md` | word for word |
| `PREMISE_SHAPE`, `premise()` idea/script/revise variants | `briefs/premise.md` | word for word; adds `<chosen_logline>` block when one is chosen |
| `SCRIPT_FORMAT` (`=== CHANGES ===`), `script_draft()`, `script_revise()` | `briefs/script_format.md`, `script_draft.md`, `script_revise.md` | word for word; `split_changes` ported |
| `CRITIQUE_SHAPE`, `critique()` | `briefs/critique.md` + `critique_schema.py` | section texts kept as instructions and as JSON-schema field descriptions; adds `notes[]` with `quote` and `criterion`, and `rubric_scores[]` |
| craft notes loaded from `~/.claude/skills` (storycraft, audience-psychology, hooks-retention) | `packs/story-craft/*.md` | **not copied** (private); written fresh with sources cited |
| `FILM_HARNESS.md` §4 gates A and B | `studio/projects/checklists/premise.yaml`, `script.yaml` | the five checks each from `films.GATES`, word for word; the critique's "each harness invariant" reads this checklist |
| `STORY_STAGE_CHECKS.md` (hook, coherence, payoff) | `packs/story-rubric/rubric.yaml` criteria | written fresh (file is missing) |
| new | `briefs/loglines.md` | written fresh for D3 |

Each brief file has front matter `id` and `version`. Rendering uses `str.format`-style placeholders only.
The rendered system and task prompts are stored once in `prompt_snapshots` (deduplicated by sha256), and
every version and critique's `lineage` holds: `prompt_snapshot_id`, brief ids@versions, rubric id@version,
model, `model_call_id`, input version ids, fact ids, note ids, cost. learning-loop later moves the briefs
into its prompt library under the same ids.

### Versioned-document engine (`studio/writing/docs.py`)
Ports `films.Store` onto tables, generic over `kind` so preproduction-and-references may reuse it for
breakdown and cards. Rules (from films.py):
- A version is never updated; only its `name` column is writable (column-level grant).
- `based_on = {upstream_item_id: upstream approved_version_id}` captured at creation.
- Approval points at one version; each approve or unapprove appends to `item_approvals`.
- Status (computed on read): `working` if a `writing.*` job for the item is queued or running; `empty`
  with no versions; `needs_a_look` when the latest version's `based_on[upstream]` differs from the
  upstream's approved version and the upstream has one (films.py `stale`); `approved` when approved is
  the latest; else `review`.
- Script items take a `round` from `writing_settings.script_round` (row locked `FOR UPDATE`) for every
  draft and critique; script versions take colour `REVISION_COLOURS[(n-1) % 9]`.

### Tables (migration 0004; tenant tables carry company_id + RLS)
| Table | Columns |
|---|---|
| `writing_settings` | project_id pk, entry (`idea`,`script`), idea_text, brief, script_round int, started_by, started_at |
| `work_items` | id, project_id, kind (`premise`,`script`, later others), key, title, upstream_item_id null, approved_version_id null; unique (project_id, kind, key) |
| `work_versions` | id, item_id, project_id, n, round null, role (`draft`,`revision`,`hand`,`pasted`,`imported`), name null, body text, changes text, data jsonb null, by_user_id, by_model bool, based_on jsonb, lineage jsonb, colour null, created_at; unique (item_id, n) |
| `item_approvals` | id, item_id, version_id, approved_by, approved_at, ended_at null |
| `version_notes` | id, version_id, text, quote null, line_from null, line_to null, by, at, done_by_version_id null |
| `critiques` | id, version_id, round, body_md, data jsonb, rubric_id, rubric_version, score numeric, passed bool, lineage jsonb, created_at |
| `critique_notes` | id, critique_id, kind (`false`,`fix`,`gap`,`audit`), quote, line_from null, line_to null, located bool, issue, fix, criterion_id null |
| `story_facts` | id, project_id, text, kind (`decided`,`true`,`open`), where_ref, source, status (`proposed`,`kept`,`skipped`), origin_type (`version`,`critique`,`hand`,`research`), origin_id null, created_by, updated_at; unique (project_id, lower(btrim(text))) |
| `fact_events` | id, fact_id, by, at, field, old, new |
| `ideas` | id, project_id, text, by_user_id null, by_model bool, model_call_id null, status (`idea`,`kept`,`cut`), chosen bool, created_at; partial unique (project_id) where chosen |
| `idea_votes` | idea_id, user_id; pk both |
| `idea_events` | id, idea_id, by, at, action, old_text, new_text |
| `prompt_snapshots` | id, sha256 unique per company, system text, task text, created_at |
| `tts_cache` | key (sha256 of voice + text), voice, asset_id, chars, seconds; pk (company_id, key) |
| `users` (altered, not tenant) | + read_speed numeric default 1.0 |

### Jobs (pool `llm` unless noted)
`writing.premise`, `writing.loglines`, `writing.script_draft`, `writing.script_revise`,
`writing.critique`, `readaloud.voice` (pool `gen`). Each loads approved upstream text, kept facts, open
notes and the chosen logline, renders the briefs, calls `llm.complete(feature=..., stage=...)` with
streaming into job text events (premise, draft, revise) or with a JSON schema (critique, loglines), then
writes the version or critique in one transaction with its lineage, proposed facts and done notes.
Output clean-up: strip code fences and Markdown emphasis from Fountain; reject an empty body (job fails
with the model's text in the error).

### Quotes for writing runs
`llm.estimate(feature, model, input_chars)` uses a per-model price table in config (characters / 4 as
tokens, an expected output size per feature); adapters on an included plan (`claude_cli`) return
`{cost_usd: 0, included: true}`. `GET /projects/{id}/writing/estimate?action=&version_id=` returns it.
Run endpoints take `max_cost_usd`; when the estimate is above zero and the ceiling is missing → 422 with
the estimate; when the estimate exceeds the ceiling → 409 with the new estimate. Actual cost lands in
`usage_events` (people-and-roles) with `stage_kind`.

### Critique anchoring and scoring
The critique schema's `notes[].quote` is matched against the version body after normalising whitespace
and quote marks: exact substring first, then the longest sentence of the quote of 20+ characters;
offsets map to line numbers; unmatched notes are `located=false`. `rubric_scores[]` must cover every
criterion id of the installed rubric (schema enum); total = weighted mean; `passed = total >= pass_mark`.
`body_md` renders the prototype's section headings and tables from `data`, so the reading view matches the
prototype. Gap rows with `open_on_purpose=true` have a "Keep open" action creating a kept `open` fact.

### Starter packs (minimal reader until content-packs lands)
`packs/story-rubric/pack.yaml` (id, version, licence CC-BY-4.0, sources) and `rubric.yaml` (criteria:
id, name, question, guidance, weight; `pass_mark: 0.70`), with criteria for hook, coherence, payoff,
want vs need, specificity, turns not polish, one-pass clarity. `packs/story-craft/` holds short Markdown
notes per stage (premise, script, critique). `studio/writing/packs.py` reads them at start-up and fails
start-up if a required file is missing. Each pack has a test file checking its structure.

### Gate and board integration
- Checklists: `premise.yaml` (Gate A) and `script.yaml` (Gate B) ported from `films.GATES`.
- `gate_requirement('premise')`: an approved premise version. `gate_requirement('script')`: an approved
  script version that is not `needs_a_look`.
- `gate_snapshot`/`current_versions`: Gate A `{premise}`; Gate B `{script, premise}`, so re-approving the
  premise flags both the script and Gate B.
- `require_passed(project, 'script')` guards model drafts, revisions and script approval; hand writing,
  import and critique are allowed any time.
- Solo approve-and-pass: `POST .../approve?pass_gate=true` approves, then passes the gate in the same
  transaction when the checklist is complete (the web app sends it only in solo mode).
- `next_steps`: Write / Draw the premise, Review premise vN, Choose a logline, Draft the script, Critique
  draft N, Revise draft N, Approve draft N, Needs a look.
- Item types registered for shares, task links and activity: `premise_version`, `script_version`,
  `critique`, `story_fact`, `idea`. Every mutation calls `activity.record`.

### Permissions
Runs, hand edits, imports, names, facts, ideas and votes: `content.edit`. Approve and unapprove:
`content.approve` (plus `gates.approve` and the approver rule for `pass_gate`). Notes: `comments.create`.
Reading and read-aloud: `projects.view`, filtered by `shares.visible()` for clients.

### Endpoints (under `/api/projects/{id}`)
| Method, path | Permission |
|---|---|
| POST `/writing/start`, PATCH `/writing/brief`, GET `/writing` (items, statuses, rounds) | `content.edit` / `projects.view` |
| GET `/writing/estimate?action&version_id` | `content.edit` |
| POST `/premise/run` {max_cost_usd, from_version_id?} | `content.edit` |
| POST `/script/draft`, POST `/script/revise` {version_id, max_cost_usd} | `content.edit` + Gate A |
| POST `/versions/{vid}/critique` {max_cost_usd} | `content.edit` |
| GET `/items/{kind}/versions`, GET `/versions/{vid}`, GET `/versions/{a}/diff/{b}` | `projects.view` (+ shares) |
| POST `/items/{kind}/versions` (hand edit), POST `/script/import` (multipart), GET `/versions/{vid}/fountain` | `content.edit` / `projects.view` |
| PATCH `/versions/{vid}` {name} | `content.edit` |
| POST `/versions/{vid}/approve[?pass_gate=true]`, POST `/items/{kind}/unapprove` | `content.approve` |
| POST `/versions/{vid}/notes`, POST `/notes/{nid}/done` | `comments.create` |
| GET `/critiques/{cid}`, POST `/critiques/{cid}/gaps/{i}/keep-open` | `projects.view` (+ shares) / `content.edit` |
| GET, POST `/facts`; PATCH `/facts/{fid}`; GET `/facts/{fid}/history` | `projects.view` / `content.edit` |
| GET, POST `/ideas`; POST `/ideas/generate` {count, max_cost_usd}; PATCH `/ideas/{iid}`; POST `/ideas/{iid}/vote`, `/ideas/{iid}/choose` | `projects.view` / `content.edit` |
| POST `/readings` {doc_type, doc_id, start}, GET `/readings/{job_id}`; (global) GET `/readaloud/config`, PATCH `/me/settings` {read_speed} | `projects.view` (+ shares) |

### Read-aloud
The server splits a document into paragraphs (Markdown: blank-line blocks with syntax stripped for
speech; Fountain: one element per paragraph, a cue spoken with its dialogue) so authorisation and
splitting are the same for every client. Voice adapters: `browser` (default; the web app uses
`speechSynthesis` with `rate = read_speed`), `http` (the prototype's Qwen3-TTS server contract: POST texts,
voice and instruct; returns base64 WAVs; URL from `STUDIO_VOICE_URL`), `fake` (tests). With `http`, a
`readaloud.voice` job voices from the start paragraph in batches of four (prototype `BATCH`), caches each
WAV as an asset under `tts_cache`, and emits `{index, url}` job events read over SSE; starting a reading
cancels the user's previous `readaloud.voice` job. Voice time is recorded as usage with cost 0 and GPU
seconds. The player (shared component) highlights the current paragraph and scrolls it into view.

### Screens (web; `studio-design/screens/03-brainstorm.png`, `04-script.png`)
- **Start** (writing tab before start): idea or paste script, optional brief.
- **Brainstorm** (`/p/[id]/brainstorm`): index cards (model suggestions tinted yellow), vote, keep, cut,
  edit, choose, "More loglines" with estimate; history drawer per card.
- **Premise** (`/p/[id]/premise`): document view, version rail (by, model, date, approved stamp),
  notes margin, revise with estimate, hand edit, Gate A panel (from projects-and-board).
- **Script** (`/p/[id]/script`): screenplay view tinted by revision colour, rounds list (01 draft · 02
  critique...), Fountain editor with save-as-version and name, import/export, compare view (side by side),
  Gate B panel; **Critique** view with sections, line notes in the margin linked to lines, "not located"
  list, rubric panel (score per criterion, pass mark), gaps table with "Keep open".
- **Facts** panel in the margin of every writing page and `/p/[id]/facts` with proposed / kept / skipped
  tabs and history.
- **Read-aloud** bar on every document view: play, pause, speed (0.5–2×), current paragraph highlight.

## Risks / Trade-offs

- [Structured critique reads flatter than the prototype's free Markdown] → section instructions are the
  ported text; a recorded-fixture test renders `body_md` and checks every prototype heading; quality is
  compared on THE COUNT's drafts by hand before archive.
- [Quotes often paraphrased, so notes fail to locate] → the schema description demands verbatim quotes;
  the fallback matches the longest sentence; unlocated notes stay visible, never dropped.
- [Long scripts exceed context with premise, facts and critique] → task prompts include only approved
  upstream, the version under work and its latest critique (prototype rule); the estimate shows size.
- [Model drift breaks the `=== CHANGES ===` / `=== FACTS ===` tails] → parsers tolerate a missing tail
  (prototype behaviour); tests cover missing and malformed tails.
- [Browser voices differ by OS] → acceptable for a free default; the voice server gives a consistent voice.

## Migration Plan

Migration 0004 adds tables; no data moves from the prototype (its film folders stay as reference).
Downgrade drops them. The four prototype films can be imported later with a one-off script if wanted.

## Implementation notes

Recorded by ds1 (groups 1, 2, 3, 6) while building; the decisions above still stand except where noted.

- **Briefs.** `apps/api/studio/writing/briefs/*.md` hold the prototype's texts word for word (front matter
  `id`, `version`; named parts split by `-- name --`; `str.format` with literal braces doubled). Golden
  tests render them against `prototype/server/briefs.py`. Three texts are new: the `gates` part of
  `system` (replaces `FILM_HARNESS`, which named the prototype's file layout), the premise
  `chosen_logline` part, and the critique `structured` part; `loglines.md` is new as a whole.
- **FACTS rule on the premise.** The prototype asked only drafts and critiques for facts; the spec has
  every premise propose them too, so the premise task ends with the ported FACTS rule.
- **Stale rule** follows `films.py`: a version made before any upstream approval (`based_on` value None)
  never needs a look; only a version made from an upstream version that is no longer the approved one.
- **Rounds.** One counter per project (`writing_settings.script_round`, locked `FOR UPDATE`) numbers
  script drafts and critiques alike; only `script` versions take a round and a WGA colour.
- **Version bodies** are immutable at the database: `studio_app` has INSERT/SELECT on `work_versions` and
  UPDATE only on `name`.
- **Estimates.** `studio/llm/estimate.py` prices tokens as characters / 4 plus an expected output size
  per feature, from a table of first-party API prices (Opus 5.5 $4/$20, Sonnet 5.5 $2/$10, Haiku 5.5
  $0.10/$0.50, Fable 5.2 $8/$40 per million); an unknown model is priced like Opus 5.5, rounded up to the
  cent. `claude_cli` and the fake adapter are included (cost 0) unless the fake is set paid
  (`FAKE.paid`, or `"_paid": true` in the `STUDIO_FAKE_REPLIES` file the e2e tests use).
  `studio/writing/quote.check()` applies the ceiling rule (422 `cost_ceiling_required`, 409
  `cost_ceiling_exceeded`, both with `estimate`). The writing model is `STUDIO_WRITING_MODEL`
  (default `claude-opus-5-5`). `GET /writing/estimate?action=` dispatches to estimators each module
  registers (`premise`, `loglines` here; script and critique in the script module).
- **Hand-added facts are kept** (spec: "the fact is kept"); proposed facts start `proposed`. Adding a
  text the project already has returns the existing fact with 200 instead of 201.
- **Approve with `pass_gate`** approves first, then tries the gate in a savepoint: an incomplete checklist,
  an unmet requirement or a missing `gates.approve` leaves the approval standing and reports
  `gate: {passed: false, error}`. The route checks `gates.approve` itself, as the gate routes do.
- **Hooks for the script module.** `service.VERSION_CRITIQUES`, `service.EXTRA_ROUNDS` and
  `service.estimator()` let the script and critique code add critiques to version lists, critique
  rounds to `GET /writing`, and estimators, without the writing routes importing it.
- **Read shapes** agreed with the web session: `GET /writing` (items with status, approved and latest
  numbers, needs-a-look reason; rounds; chosen logline), version lists with `critiques`, notes inline in
  `GET /versions/{vid}`, idea cards with `votes`/`voted`, idea and fact histories.
- **Deploy gap (not fixed here).** The API image is built from `apps/api`, so `packs/` is not in it and
  `packs.check()` would stop start-up in compose. The deploy owner should add the repo-root `packs/` to
  the image (e.g. a compose `additional_contexts` entry and `COPY --from=packs . /srv/packs`) and set
  `STUDIO_PACKS_ROOT=/srv/packs`.

Recorded by ds2 (groups 4, 5, 7).

- **Read-aloud splitting.** Only heading-like pieces (headings, scene headings, transitions, centered
  text) shorter than 60 characters fold into the next paragraph; the prototype folded every short piece,
  which merged a cue's short speech into the next one. Fountain notes `[[...]]` and boneyard `/* */` are
  removed before splitting but their line breaks are kept, so paragraph line numbers stay true.
- **Voice job events.** `readaloud.voice` adds the job event kind `voiced` ({index, url, cached}) after a
  `progress` event ({message, total, ready}); migration 0004_5 widens `job_events_kind_check` for it.
  The `tts_cache` key is per company (sha256 of voice key and text); its clips are project-scoped assets,
  so a cached clip found in another project of the same company is reused, and a lost insert race
  deletes its own asset. On "GPU is full" the batch halves down to one, then waits 15 s between tries.
- **Read speed** is stored on `users.read_speed` (0.5-2.0, steps of 0.05); it is read by
  `GET /readaloud/config` and written through pb2's `PATCH /me/settings`.
- **Who may read what aloud.** `documents.load` checks `shares.can_see` for every document: a version by
  its `premise_version`/`script_version` item type; a critique when it, or the script version it
  critiques, is visible. `GET /critiques/{cid}` uses the same rule.
- **Critique shape.** The structured reply follows the prototype's sections (`working`, `false`,
  `gate_b` ledgers, `hook_coherence_payoff` with exactly three rows, `muted_read`, `montage`, `gaps`,
  `diagnostics`, `summary`) plus `notes[]` and `rubric_scores`. `rubric_scores` is an object with one
  required key per criterion id (stricter than a list with an enum: no criterion can be skipped or
  repeated); it is stored as the list `[{criterion_id, name, score, reason, weight}]`. An optional
  `facts` field carries the FACTS rule's facts, since structured output cannot have a `=== FACTS ===`
  tail (one line added to the critique brief's `structured` part). Notes and the reply's other quotes are
  rendered in `body_md` with the prototype's headings; a "Story rubric" table follows them.
- **Anchoring** normalises curly quotes, dashes, the ellipsis character and whitespace on both sides,
  ignores the critic's own surrounding quote marks and ellipses, and splits the fallback sentences on
  sentence ends and ellipses (not dashes). `critique_notes` keeps `located` consistent with its line
  numbers by a check constraint.
- **Critiques are append-only** for the app role (select and insert on `critiques` and
  `critique_notes`); a second critique of a draft is a new row taking the next shared round.
- **Critique run** returns `JobOut` (202) like the premise run; `GET /versions/{vid}/critiques` lists a
  version's critiques newest first.
- **Fountain clean-up** removes code fences, a leading title page, Markdown headings, bold/italic
  markers, list bullets and horizontal rules, and collapses three or more blank lines; Fountain
  transitions, centered text, `(V.O.)` cues and `MUSIC:` lines are left alone. An empty result fails the
  job with the model's reply in the error. The chosen logline reaches the draft prompt appended to the
  idea text (the draft prompt has no separate slot for it) and is named in the lineage.
- **Import** reads UTF-8 (a BOM is dropped, CRLF becomes LF), at most 2 MB, as an `imported` version
  named after the file; export returns the stored text unchanged as `<title>-v<n>.fountain`, so a round
  trip is identical. `PATCH /versions/{vid}` sets or clears a version's name (any writing version).
- **Diff** is `difflib.SequenceMatcher` over lines without autojunk; a replaced block lists its removed
  lines before its added ones. Comparing versions of different documents is 422.
- **Gate B.** `gate_requirement('script')` also names the needs-a-look reason when that is what is
  unmet. Next steps: Draft the script; Critique draft N; Read the critique of draft N, then Revise draft
  N (critique did not pass) or Approve draft N (it passed); Needs a look (kind `attention`).

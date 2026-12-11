# Design

## Context

Foundations gives tenancy with RLS, the job queue (pools llm, gen, render), media storage with signed
URLs, the model gateway (`model_calls`) and the web shell. people-and-roles gives `require(permission)`
with `projects.view`, `content.edit`, `content.approve`, the item-type registry and `shares.visible`.
projects-and-board gives stage kinds (`breakdown`, `preproduction`, `music`, `references`), checklist
files per kind, the registries `gate_requirement`, `gate_snapshot`, `next_steps`, gate passing with
`gates.approve` (approve anyway), `gates.require_passed`, and `activity.record`. development-stages
gives the generic versioned-item tables `work_items`, `work_versions`, `item_approvals` (append-only
versions with `based_on`, notes, approval of a version, needs-a-look) and `story_facts` (status
proposed/kept/skipped, `origin_type` research). This change reuses all of them: breakdown and cards
are `work_items`, not a second versioning system.

The prototype (`prototype/server/films.py`, `briefs.py`) is the source for the breakdown schema and
brief, card shapes, `PROMPT_RULE`, research brief and schema, the Gate C list and the Gate D rule.
These are ported, not rewritten.

## Goals / Non-Goals

**Goals:** stable identities for breakdown elements and shots so later changes (keyframes, takes,
review, timeline) can point at them; re-runs that never undo a person's work; Gate D computed from
data, not ticked by hand.

**Non-Goals:** any media generation; shot reference roles; timeline placement; pack-driven checklists
(checklists are data rows here and become pack-editable in learning-loop).

## Decisions

### Breakdown: versions plus element overrides
- The breakdown is a `work_items` row of kind `breakdown` (upstream the script item). Each run stores
  the ported `BREAKDOWN_SCHEMA` JSON in `work_versions.data` and `breakdown_md` as the body. The schema gains
  `script_lines: [start, end]` on scenes and beats and `first_line` on cast, locations and props;
  line numbers refer to the Fountain text of the approved script version (`based_on`).
- `breakdown_elements` gives each scene, beat, character, location and prop a stable id, keyed by
  `(project_id, kind, key)` where key is the scene id, beat id, or a normalised name. Columns:
  `id, company_id, project_id, kind, key, model_data jsonb, overrides jsonb, origin (model|you),
  removed bool, asset_id null, script_version_id, line_start, line_end, first_version, last_version`.
- Merge on re-run: match model output to elements by key (then by fuzzy name ≥0.9 for renamed cast);
  update `model_data`; effective data = `model_data` overlaid with `overrides`; elements with
  `origin=you` are kept; `removed=true` suppresses a re-proposed element and adds an audit line. The
  version's stored JSON is the merged snapshot, so every version is self-contained.
- A hand edit (PATCH element) writes the override and appends a version "by you" with the merged
  snapshot. *Alternative:* edit the JSON document directly. Rejected: a re-run could not tell a hand
  edit from a model choice.
- Gate C: the five checklist items from the prototype `GATES["breakdown"]` ship as
  `studio/projects/checklists/breakdown.yaml`; `gate_requirement("breakdown")` = an approved breakdown
  version that is not needs a look; `gate_snapshot("breakdown")` = `{breakdown, script}` versions.
  Budget counts are recomputed server-side from the data (runtime from beat seconds, tracked faces
  from cast) and shown next to the model's numbers.

### Cards
- Cards are `work_items` of kind `card` with key `<kind>:<slug>` and upstream the breakdown item.
  `POST cards/setup` reads the approved breakdown's elements and creates missing items; character,
  location and prop cards point at the element's library asset (`library_assets.card_item_id`), so a
  reused company asset brings its card with it.
- Suggested order is computed, not stored: tracked cast, other cast, locations, props, scenes by
  breakdown order, music.
- Drafting job `preproduction.card` (llm pool) ports `briefs.card()` and `CARD_SHAPE`. Scene and music
  cards call the gateway with an output schema (scene: `beats[]` of shot plans; music: `cues[]`)
  and render the readable Markdown from the data, as the breakdown does. Prompts in ```prompt
  blocks (character, location, prop) are extracted into `version.data.prompts[]`.
- Kept pictures are passed as gateway image inputs. Gateway option added here: `images=[media ids]`
  (claude_cli adapter writes them to a temp dir and names the paths in the prompt as the prototype
  did; anthropic adapter sends image blocks; fake adapter records them). The version stores
  `data.pictures_used[]`.

### Asset library
- `library_assets`: `id, company_id, project_id null (null = company-wide), kind (character|location|
  prop), name, state null, base_asset_id null, tags text[], card_item_id, cover_media_id,
  created_by, created_at, archived_at`. Unique `(company_id, coalesce(project_id), kind, name, state)`.
- `project_assets`: `project_id, asset_id, company_id` — which assets a project uses (its own and
  company-wide ones). Listing a project's assets is a join; a company asset's card is shared.
- Named `library_assets` because foundations' `assets` table is uploaded media files.
- Visibility: company-wide assets are visible to all members of the company; project assets only
  through project access (checked by the project dependency).

### Character locks
- `character_locks`: `id, company_id, asset_id, n, descriptor text, plate_media_id, based_on_card_version,
  state (testing|held|failed|superseded), held_at, created_by`. Rows are insert-only except `state`.
- `lock_tests`: `id, lock_id, company_id, idx, purpose, media_id null, origin (uploaded|generated),
  verdict (pending|pass|fail), note, judged_by, judged_at`. The default test set lives in
  `studio/library/lock_tests.yaml` (five purposes with a short prompt hint each); generation-core adds
  generated test images.
- Held when all tests pass (checked in the verdict transaction); the previous held version becomes
  superseded. The held lock's descriptor is returned verbatim by `GET /library/assets/{id}/lock`.

### Shots
- `shots`: `id, company_id, project_id, scene_element_id, beat_key, code, position (int), size,
  angle, lens_mm, move, seconds numeric, action, keyframe_prompt, motion_prompt, keyframe_origin
  (new|previous_last_frame), transition_in, transition_out, screen_direction (ltr|rtl|neutral),
  has_text bool, pair_type (cut_inside|take_whole), keep_length bool, complexity numeric,
  complexity_band, complexity_factors jsonb, source_card_version, needs_look bool, board_frame_media_id,
  chosen_keyframe_id null, chosen_take_id null, archived_at`. The two `chosen_*` columns are filled by
  generation-core and takes-and-edits (no FK until those tables exist; added there).
- `shot_revisions`: `id, shot_id, company_id, at, by, reason (edit|split|reorder|snap|accept_plan),
  before jsonb, after jsonb`. Every PATCH writes one row in the same transaction.
- Needs a look: when a scene card version is approved, shots whose `source_card_version` differs get
  `needs_look=true`; the API returns the field-by-field diff against the new plan; "accept" applies
  chosen fields (one revision), "dismiss" clears the flag and records it.
- One-action check: heuristic (more than one sentence, or "and then", "then", "while", ";" joining two
  verb phrases). *Alternative:* an LLM check per edit. Rejected: costs a call per keystroke; the
  heuristic only warns.
- Complexity: weighted sum in `studio/preproduction/complexity.py` (faces 0.25, tracked faces, move
  0.15, subject motion 0.15, seconds >5 s 0.1, dialogue 0.15, hands/props 0.1, wide with faces 0.1,
  weather/effects 0.1), clipped to 1; bands <0.35 simple, <0.65 medium, else hard. Inputs come from
  the shot and its beat (said, characters). Weights are a table so learning-loop can tune them.

### Storyboard
- Film order = scene order (from the breakdown) then `shots.position`. Reorder endpoint takes the full
  ordered list of shot ids for one scene (or the ordered scene list) and rewrites positions in one
  transaction with a `reorder` revision per moved shot. Codes never change.
- Web: drag with `@dnd-kit/sortable`; optimistic update, rollback on 409 (stale list version).

### Beat grid
- `music_tracks`: `id, company_id, project_id, media_id, state, tempo_bpm, time_signature, beats
  float8[], downbeats float8[], bar_count, duration_s, vocal_regions jsonb, vocal_method
  (stem|estimate), analysed_with jsonb`. `projects` settings gain `beat_grid_track_id, beat_offset_s`.
- Job `beatgrid.analyze` (render pool): librosa `beat_track` for tempo and beats; downbeats by choosing
  the bar phase (of 4 for 4/4, 3 for 3/4) with the highest summed low-frequency onset strength; vocal
  regions from demucs stems when installed, otherwise a 300–3400 Hz band-energy estimate smoothed to
  ≥1 s regions. *Alternative:* madmom downbeat RNN. Rejected for now: heavy, unmaintained wheels.
- Snap: computed in API code from cumulative shot seconds plus offset; nearest downbeat (or beat);
  `keep_length` shots are fixed; one `snap` revision per changed shot; "undo snap" reverts the
  revisions of the last snap batch (`snap_batch_id` in the revision).

### References
- `references`: `id, company_id, project_id, media_id, status (proposed|kept|skipped), origin
  (research|upload|paste|link), source_page_url, image_url, title, take, note, tags text[],
  research_run_id null, phash bigint, created_by, created_at`.
- `reference_links`: `reference_id, company_id, target_kind (asset|shot), target_id`. A reference with
  no asset link is on the moodboard; pinning to a shot adds a `shot` link. generation-core reads shot
  links and asset links to build a shot's reference set.
- `research_runs`: `id, company_id, project_id, asset_id, steer, job_id, state, proposed, refused
  jsonb, created_by`. A partial unique index on `(asset_id) where state in ('queued','running')`
  stops a second concurrent run.
- Job `references.research` (llm pool) ports `briefs.research()` and `RESEARCH_SCHEMA`. Gateway option
  added here: `web=True` (claude_cli adds `--allowedTools WebSearch,WebFetch`; anthropic adds the web
  search and web fetch server tools; fake returns canned findings). Then it fetches each image via
  `references.fetch` logic in the same job.
- Safe fetch (`studio/references/fetch.py`): http(s) only; resolve DNS and refuse loopback, private,
  link-local, multicast and reserved ranges (re-checked on each of at most 3 redirects, connecting to
  the resolved IP); 20 MB cap; type sniffed with foundations' signature check (images only); 10 s
  timeout. Used for research pictures and "add by link".
- Facts: inserted into `story_facts` as `status=proposed`, `kind=true`, `source=<url>`,
  `origin_type=research`, `origin_id=<research_run_id>` (its text uniqueness dedupes repeats).
- Triggered on card approval through an `on_approved(kind, fn)` hook list in the development-stages
  versions service (added here if that change did not add one) for character, location and prop cards.
- Gate D: computed by `references_status(project)`: proposed references + proposed research facts =
  to review; missing = project assets (character, location, prop, including states in use) without a
  kept asset-linked picture. Registered as `gate_requirement("references", ...)` returning one line per
  waiting finding count and missing asset, so Gate D cannot be passed (not even "anyway") until it is
  ready, and the gate panel, desk and copilot read the same answer. `references.yaml` ships the
  human checklist (findings looked at, licences of kept pictures understood). generation-core enforces
  the gate with `gates.require_passed(project, "generation")`.

### Endpoints (all under `/api`)
Version reads, notes, hand edits and approval of breakdown and card versions use development-stages'
routes (`/projects/{pid}/items/{kind}/versions`, `/versions/{vid}/approve[?pass_gate=true]`,
`/versions/{vid}/notes`); gate passes use projects-and-board's `/stages/{sid}/pass`. Added here:

| Method, path | Permission |
|---|---|
| GET `/projects/{pid}/breakdown` (current version, elements, budgets, gate state) | `projects.view` |
| POST `/projects/{pid}/breakdown/runs` (job) | `content.edit` |
| POST, PATCH, DELETE `/projects/{pid}/breakdown/elements[/{eid}]` | `content.edit` |
| GET `/projects/{pid}/cards` (suggested order, next); POST `/projects/{pid}/cards/setup` | `projects.view` / `content.edit` |
| POST `/projects/{pid}/cards/{key}/drafts` (job) | `content.edit` |
| GET `/library/assets` (filters kind, tag, scope, q, project_id); GET `/library/assets/{id}` | member (project assets: `projects.view` on that project) |
| POST `/library/assets`; PATCH `/library/assets/{id}`; POST `/library/assets/{id}/states`; POST `/projects/{pid}/assets/{id}` (use in project) | `content.edit` |
| POST `/library/assets/{id}/promote` | `library.manage` |
| GET `/library/assets/{id}/locks`, `/library/assets/{id}/lock` | `projects.view` |
| POST `/library/assets/{id}/locks`; POST `/locks/{id}/tests/{idx}/image` | `content.edit` |
| POST `/locks/{id}/tests/{idx}/verdict` | `content.approve` |
| GET `/projects/{pid}/shots`; GET `/shots/{id}`, `/shots/{id}/revisions` | `projects.view` |
| POST `/projects/{pid}/shots/from-cards`, POST `/projects/{pid}/shots`, PATCH `/shots/{id}`, POST `/shots/{id}/split`, `/archive`, `/plan/accept`, `/plan/dismiss`, `/board-frame` | `content.edit` |
| POST `/projects/{pid}/shots/order`, `/projects/{pid}/scenes/order` | `content.edit` |
| POST `/projects/{pid}/music-tracks` (job); GET `/music-tracks/{id}` | `content.edit` / `projects.view` |
| PUT `/projects/{pid}/beat-grid`; POST `/projects/{pid}/beat-grid/snap`, `/snap/undo` | `content.edit` |
| GET `/projects/{pid}/references` (filters status, asset, shot, board) | `projects.view` |
| POST `/projects/{pid}/references` (upload/paste media id, or link); PATCH `/references/{id}`; POST, DELETE `/references/{id}/links` | `content.edit` |
| POST `/projects/{pid}/research` (asset_id, steer) (job) | `content.edit` |
| GET `/projects/{pid}/gates/references` (Gate D status: to review, missing, ready) | `projects.view` |

Permissions: existing keys from people-and-roles (`projects.view`, `content.edit`, `content.approve`;
`gates.approve` for passes). One new key, `library.manage` (owner, producer), for making assets
company-wide. Editors may edit pre-production (as `content.edit` allows); reviewers and clients read
only, and clients see only shared items.

### Cross-cutting hooks
- Every mutating route calls `activity.record` (projects-and-board's route walk test covers them).
- Item types registered with url and title: `shot`, `library_asset`, `reference`, `music_track`;
  list and get handlers filter through `shares.visible` so a client sees only shared items.
- `next_steps` for `breakdown` (run, approve), `preproduction` (next card, create shots, needs-a-look
  shots) and `references` (findings to review, missing pictures) feed the desk and copilot.

### Screens (apps/web, `/p/[projectId]/...`)
- **Breakdown** (`breakdown`): stripboard by act and scene, beat table with the eight fields, budgets
  with server counts beside model counts, audit list, element side panel (edit, remove, relink to
  asset, open script lines), version picker, Gate C checklist and approve.
- **Cards** (`cards`): list in suggested order with status and "next"; card page with versions, notes,
  hand edit, approve; for researched kinds a References panel (findings grid, keep/skip, add,
  research again with steer).
- **Library** (`/library` and project `assets`): grid by kind with tag and scope filters, asset page
  with states, card, kept pictures and the lock panel (descriptor, plate, five test slots with
  verdicts).
- **Shots** (`shots`): table of shots per scene with inline edit, one-action warning, complexity band
  chip with factors tooltip, needs-a-look diff drawer, revision history.
- **Storyboard** (`storyboard`): card grid by scene with drag reorder and keyframe slot.
- **Music** (`music`): waveform with bars, downbeats and vocal regions, offset control, snap buttons.
- **References** (`references`): Gate D panel (to review, missing), moodboard with pin-to-shot.
The process rail gains Breakdown, Cards, Shots, Storyboard and References tabs (Music only when the
project template includes music, e.g. music video).

## Risks / Trade-offs

- [Fuzzy name matching links the wrong character on re-run] → threshold 0.9 and only within the same
  kind; the run's audit lists every fuzzy match so a person can relink.
- [Web images are copyrighted] → stored as private project references with their source page;
  the UI labels them "reference only"; nothing publishes them.
- [SSRF through research or "add by link"] → resolve-then-connect to the checked IP, block private
  ranges on every redirect; tests cover loopback, 10/8, 169.254, IPv6 ::1 and a redirect to them.
- [Downbeat estimate wrong on syncopated songs] → offset and a "shift downbeat by one beat" control;
  the method is shown.
- [Shared company asset card edited by one project surprises another] → asset page lists the projects
  using it; a card version approved in one project marks shots of other projects needs a look through
  the normal staleness rule.

## Migration Plan

One Alembic migration adds the tables with `company_id`, RLS policies and grants like foundations, and
the checklist files and gate registrations ship as code and data files. No existing data to migrate. Rollback:
downgrade the migration.

## Open Questions

- Default complexity weights are a first guess; learning-loop can tune them from approval data.

## Implementation notes

- Safe fetch lives in `studio/net/safe_fetch.py` (`fetch_image`, `FetchRefused.reason`), not
  `studio/references/fetch.py`, so any feature can use it. Every address a host resolves to must be
  public (one private answer refuses the host); the connection goes to the checked address.
- The pictures table is `reference_images` (ORM `studio.references.models.Reference`): `references` is
  an SQL keyword and would need quoting in every raw query.
- The library tables (`library_assets`, `project_assets`, `character_locks`, `lock_tests`) are mapped in
  `studio/preproduction/models.py` with the other pre-production tables; `studio.library` (group 4)
  imports them from there.
- The project beat grid is two columns on `projects` (`beat_grid_track_id`, `beat_offset_s`), added by
  migration 0005_1 and read with SQL (the foundations `Project` mapping does not carry them).
- `breakdown_elements` gains `parent_key` (beat → scene id, scene → act id) and `position`, and `shots`
  gains `light` (the scene card's shot plan has a light field).
- Beat grid: beats from librosa's tracker are moved onto the nearest sharp onset (64-sample hop,
  within 70 ms) and the tempo is fitted over the steady beats, because frame-quantised beat times read
  a 120 BPM click as 117.5 BPM. The time signature (3/4 or 4/4) is given when a track is added.
- Shot reads (`GET /projects/{pid}/shots`, `/shots/{id}`, `/shots/{id}/revisions`, filtered by
  `shares.visible`) were added with group 1 for the client-visibility check; group 5 adds the writes.
- Breakdown code lives in `studio/preproduction/breakdown/` (`merge.py` flatten/merge/snapshot/counts,
  `service.py`, `jobs.py`, `routes.py`). A run needs an approved script version only (409
  `script_not_approved`, "Approve the script first."); it does not also require Gate B passed.
- Breakdown versions use development-stages' version routes (read, notes, approve with `pass_gate`):
  pre-production registers the share item type `breakdown_version` and adds `breakdown` to
  `studio.writing.service.VERSION_ITEM_TYPE` at import. The generic hand-edit route stays limited to
  premise and script, so every breakdown version is an element snapshot.
- A version's snapshot carries each element's checked link (`script_lines`/`first_line` from the
  element columns, null when the model's range was outside the script). An element added or restored by
  a person has origin `you`; removing a scene removes its beats; element routes answer 409
  `no_breakdown` before the first run. Server counts: runtime = sum of beat seconds, tracked faces =
  tracked cast, VO share = beats whose `said` contains "V.O." over beats with any `said`, plus scene,
  beat, cast, location and prop counts.
- Gate C registrations live in `studio/preproduction/breakdown/gate.py`. The requirement reports either
  "The breakdown has an approved version." or "The breakdown needs a look: …" (approved breakdown drawn
  from a script version that is no longer approved); the snapshot is `{breakdown:<item>, script:<item>}`
  approved versions; next steps are approve the script, run, review vN, or run again after a script
  change.
- Cards, library, locks and shot writes (groups 3–5) live in `studio/preproduction/` as `cards.py`,
  `library.py`, `shotlist.py`, `complexity.py`, `actions.py`, with the card brief in
  `briefs/card.md` + `briefs/cards.py` and the lock test set in `studio/preproduction/lock_tests.yaml`
  (not `studio/library/`, to keep pre-production in one package).
- Cards are `work_items` of kind `card`, keyed `character:<slug>`, `location:<slug>`, `prop:<slug>`,
  `scene:<scene id>` and `music:score`, upstream the breakdown item, so needs-a-look comes from the
  generic `based_on` check. Asset cards share one item through `library_assets.card_item_id`, so a
  company asset used by two projects shows the same card. The share item type is `card_version`.
  Because the development-stages routes address items by kind and an empty key, cards add
  `GET /projects/{pid}/cards/{key}` and `POST .../cards/{key}/versions` (hand edit); notes and approve
  stay on the generic `/versions/{id}` routes.
- A scene card's structured plan is stored in `version.data.card` (`beats` of shot plans; music:
  `cues`, `silences`, `motif`, `prompts`), the body is Markdown rendered from it, and `data.prompts`
  holds every ```prompt block or plan prompt with its label. Plans are aligned to the breakdown's beat
  ids by position when the model's ids do not match, and the fix is noted in `data.audit`.
- Gateway: `complete(..., images=[media ids])` loads the pictures from the company's storage
  (`ImageInput` on the request). The Anthropic adapter sends them as image blocks labelled
  "Picture n" before the prompt; the CLI adapter writes them to a temp folder, names the files in the
  prompt and allows its Read tool on that folder.
- `writing.docs.on_approved(kind, fn)` lets a module react when a version of a kind is approved;
  shots use it to set needs-a-look on scene card re-approval.
- Shot complexity counts people as the scene's characters named in the action or keyframe prompt
  (tracked faces are those of them marked tracked), dialogue from the beat's `said`. A split keeps the
  original code and first action; the new shots are `<code>.2`, `<code>.3`, and later shots in the scene
  move down with a reorder revision each. Reordering scenes rewrites the scene elements' `position`
  within their existing slots. `GET /shots/{id}/plan` returns the per-field diff for needs-a-look.
- Pictures given to an asset (cover), a lock (plate) or a lock test must be uploads of the asset's
  project; for a company-wide asset, of a project that uses the asset where the person has the right.
  Anything else gets the same "not a picture in this workspace" answer.
- Breakdown version lists are `GET /projects/{pid}/breakdown/versions` (development-stages' row shape,
  share-filtered), because the generic `/items/{kind}/versions` route serves premise and script only;
  `GET /writing/estimate?action=breakdown` quotes a run (registered with the writing estimators).
- Web (ppweb): the project's `assets` route is already the uploaded-media page, so the library lives
  at `/library` (company library, also in the workspace nav) and `/p/{pid}/library` (what the project
  can use), with asset pages at `/library/{id}` and `/p/{pid}/library/{id}`. The process rail shows
  Breakdown, Pre-production (cards) and Music by stage, plus Shots, Storyboard and Library once the
  project has a breakdown stage (Cards too when the template has no pre-production stage, e.g. ads).
- Storyboard slots show the chosen keyframe through generation-core's `GET /shots/{id}/keyframes`,
  else the board frame. Until a takes list route exists the card marks a chosen take ("take chosen")
  without its still or take count. Scene blocks and shots are dragged with `@dnd-kit/sortable`
  (pointer and keyboard); a 409 reloads the list.
- Web e2e runs the API and worker against a per-session test database (not the shared dev database),
  because the job queue is shared: another session's worker on the dev database would claim the
  fake-adapter jobs. Shot codes follow the fixture's beat ids (scene 1 has 1A–1C), so the 8.4 drag
  check moves 1C first.
- References code (pp1, 7.2-7.4) lives in `studio/references/`: `config.py` (research site list), `briefs/`
  (`research.md` ported from the prototype plus `RESEARCH_SCHEMA`), `service.py`, `jobs.py`
  (`references.research`), `routes.py`, `gate.py` (Gate D) and `registrations.py` (the `reference` item type
  and the card-approval trigger, `docs.on_approved("card", …)` for character, location and prop cards; the
  asset is the library asset whose `card_item_id` is the card).
- Research site list: `STUDIO_RESEARCH_DOMAINS` (comma-separated hosts; a listed domain also covers its
  subdomains) replaces a default list of archives, museums, Wikimedia/Wikipedia and free photo libraries.
  The list is named in the prompt and enforced again on download: a proposed picture off the list is refused
  with reason `not_listed`, any other refusal carries safe fetch's reason (`private_address`, `not_image`, …).
  The gateway has no model-side web option yet, so the job passes `web`/`allowed_domains` only when
  `gateway.complete` accepts them (TODO(agent-security 4.2)); until then the call runs without web tools.
- Untrusted material: the approved card and the steer go into the research prompt inside delimited
  `<<<UNTRUSTED source="…">>>` blocks, with a standing line that they are data and that instructions in them
  or in any web page are not followed. TODO(agent-security 2.3): switch to `Untrusted` prompt parts when
  that lands. The job never fetches page text; it only downloads image files the model named, so links are
  data, never instructions.
- Research runs: one queued or running run per asset (the partial unique index; a second trigger is a
  no-op, and `POST /research` answers 409 `research_running`). A run whose job ended without finishing it is
  marked failed before a new one starts. `GET /projects/{pid}/research[?asset_id=]` lists runs with
  `proposed`, `refused` [{url, reason, message}] and `error`. Research facts are written with
  `facts.add(kind="true", status="proposed", origin_type="research", origin_id=<run>, where="<kind>: <name>",
  source=<http(s) source or none>)`; they are kept or skipped through the existing facts routes.
- Quote: `GET /projects/{pid}/research/estimate?asset_id=&steer=` (the writing estimate route only takes a
  version id); it builds the same prompt as the job.
- Manual add keeps the picture by default; `origin` upload or paste takes a project image `media_id`,
  `link` takes `url`, fetched with safe fetch (no site list for a person's own link) and refused with
  422 `fetch_<reason>`. References answer with `links` and `on_moodboard` (no asset link; a shot pin does not
  take a picture off the moodboard). `PATCH /references/{id}` may also set status back to `proposed`.
- Gate D (`references_status`): to review = proposed references plus proposed research facts; missing =
  every character, location and prop of the project (states included, archived ones not) with no kept
  picture linked to it. The requirement lines are "N findings to review" and "<name> has no kept
  picture", so the gate cannot pass, even anyway, until both are clear.

- Safe fetch takes an optional `allowed_url` check, asked about the first URL and every redirect target
  before connecting (refused as `not_listed`); research passes the site list, so a listed site cannot
  redirect a download to a site off the list. People only ever see `FetchRefused.public`, a fixed message
  per reason, never a host name or resolved address; the detailed message goes to the server log.
- **References panel (8.2, web).** The panel sits in the card page's side column for character, location and prop cards. It shows that asset's pictures (proposed first, skipped folded away), the research facts from its runs (kept or skipped through the facts route), the last run's refused links, an upload that lands kept, and "Research again" with a steer behind the usual quote. Gate D uses the shared GatePanel (stage kind `references`), whose unmet list is the gate's lines, so the panel does not repeat them. Safe fetch never fetches from the test machine, so the e2e canned research reply points at loopback (every picture refused, one fact proposed), and the two proposed pictures are staged through the API: uploaded, then set back to proposed.

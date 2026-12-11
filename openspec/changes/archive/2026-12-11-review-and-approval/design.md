# Design

## Context

Foundations gives tenancy (company_id + RLS), the job queue, media signing, the model gateway and the
`require(permission)` dependency. people-and-roles fills the permission table (`register()`), the `Principal`, guest access for client
members with accounts, and team mode (`workspace.team` from `/auth/me`). projects-and-board gives tasks, stage approvers (`project_stages.approver_user_id` / `approver_role`) and
`activity.record()`. generation-core stores keyframe versions with full lineage; takes-and-edits stores video takes, their
source keyframe version, and the animate action. See proposal.md for motivation; specs/ define behaviour.

## Goals / Non-Goals

**Goals:** one review model for keyframes and takes (and, later, renders) keyed by `(subject_kind,
subject_id)`; flags rich enough that the learning loop never has to re-derive lineage; gates enforced at the
action, not in the UI.

**Non-Goals:** clustering, prompt versions, eval runs (learning-loop); editable rubric versions (evals in
learning-loop replaces the built-in rubric file); notifications beyond the activity log.

## Decisions

### Subjects
Reviewable outputs are referenced as `subject_kind` (`keyframe`, `take`) plus `subject_id` (an immutable
version row from generation-core / takes-and-edits). A small resolver `review.subjects.get(kind, id)` returns
project_id, shot_id, media asset, fps, duration, source keyframe (for takes) and the lineage record. Later
kinds (timeline render) register a resolver. *Alternative:* a shared `outputs` super-table. Rejected: it
would redefine generation-core's tables.

### Tables (one migration; every table has `company_id` + the foundations RLS policy)
| Table | Columns (beyond id, company_id, project_id, created_at) |
|---|---|
| `review_verdicts` | subject_kind, subject_id, verdict (`approved`/`rejected`), reason_code, note, by_user_id, supersedes_id. Append-only; current verdict = latest row per subject (index on subject, created_at desc) |
| `review_flags` | verdict_id, subject_kind, subject_id, shot_id, reason_code, note, lineage jsonb (snapshot), prompt_version_id (nullable, filled by learning-loop), model, trace_id, status (`open`, `clustered`, `resolved`), cluster_id (nullable, learning-loop) |
| `review_marks` | subject_kind, subject_id, mark (`needs_look`), because_kind, because_id, cleared_at. Written when an upstream approval is revoked |
| `review_gate_rules` | gate (`keyframe_before_animate`), enabled, approver_user_id, approver_role (both null = generation stage approver), updated_by |
| `review_comments` | subject_kind, subject_id, frame (nullable), x, y (0..1, nullable), body, drawing jsonb (strokes, 0..1 coords), parent_id, author_user_id, author_link_session_id, client_round_id (nullable), resolved_at, task_id |
| `client_deliverables` | title, created_by, current_round_id |
| `client_rounds` | deliverable_id, number, items jsonb (ordered subject refs), sent_by, sent_at, closed_at, decision (`approved`/`changes`/null), decided_by_name, decided_at |
| `client_links` | deliverable_id, token_hash, expires_at, revoked_at, created_by |
| `client_link_sessions` | link_id, display_name, session_hash, created_at, last_seen_at |
| `auto_checks` | subject_kind, subject_id, status (`queued`,`running`,`done`,`failed`), rubric_key, rubric_version, judge_model, score, passed, criteria jsonb, usable_spans jsonb, grid_asset_id, error, job_id, trace_id |
| `project_review_settings` | autocheck_enabled (default true), grid_frames (default 9) |

Reason codes are a fixed enum in code: `looks_at_lens`, `wrong_outfit`, `duplicate_props`, `face_morph`,
`wrong_scale`, `continuity`, `other` (from craft/house-lessons.md). The lineage snapshot copies the subject's
lineage record (original and enhanced prompt, presets with their text, references, model, seed, settings,
trace id) at rejection time.

### Endpoints (under `/api`) and permissions
New permission names are registered with people-and-roles' `register()`; existing ones are reused. Read
access to a subject is `projects.view` plus `shares.visible()` for client members; another tenant's subject
is 404.
| Method, path | Permission (roles) |
|---|---|
| GET `/review/{kind}/{id}` (current verdict, history, flags, marks, check, comment counts) | `projects.view` |
| POST `/review/{kind}/{id}/verdict` | `review.verdict` (owner, producer, director, reviewer) |
| GET `/projects/{id}/review-queue`; GET `/projects/{id}/flags` | `review.queue.view` (all roles but client) |
| GET, PUT `/projects/{id}/review-gates` | view / `review.gates.manage` (owner, producer) |
| GET `/review/compare?a={kind}:{id}&b={kind}:{id}` | `projects.view` on both |
| GET, POST `/review/{kind}/{id}/comments`; PATCH `/comments/{id}` (edit own, resolve, reopen) | `comments.create` (people-and-roles; clients only on shared items) |
| POST `/comments/{id}/task` | `tasks.edit` (projects-and-board; `tasks.assign` to set an assignee) |
| GET, POST `/projects/{id}/deliverables`; POST `/deliverables/{id}/rounds` | `review.clients.manage` (owner, producer) |
| POST `/deliverables/{id}/links`; DELETE `/client-links/{id}` | `review.clients.manage` |
| POST `/review-links/{token}/session` (name); GET `/review-link/round`; POST `/review-link/comments`; POST `/review-link/decision` | link session cookie only |
| GET, POST `/review/{kind}/{id}/autocheck`; PUT `/projects/{id}/review-settings` | view / `review.autocheck.run` (owner, producer, director, reviewer) |

Deliverable and link endpoints return 404 when the company is not in team mode, matching the hidden UI.

### Verdict flow
`POST verdict` in one transaction: insert verdict (supersedes current), on reject insert the flag with the
lineage snapshot; if an approved keyframe becomes rejected, insert `review_marks` (`needs_look`) on every take
whose source is that keyframe version (lookup via takes-and-edits lineage); write an activity-log entry; after
commit fire the in-process hooks `verdict_recorded` and `flag_created` (a registry in `studio.review.events`
that learning-loop subscribes to). A later approval of the same subject clears its own marks.

### Gate guard
`review.gates.require_open(action, subject)` is called by the takes-and-edits animate endpoint (and by any
future gated action) before quoting or enqueueing. It returns or raises `GateBlocked(gate, subject, version,
approver)`, rendered as HTTP 409 `{"error":"gate_blocked","gate":...,"subject":...,"version":...,
"approver":{"id","name","role"}}`. Approver resolution: the rule's user or role, else the generation stage's
approver (user or role) from stage-gates, else the company owner (always the case for a workspace of one).
When the approver is a role, an approval by anyone holding that effective role on the project opens it. The web client
shows the 409 body inline on the disabled button; the copilot and MCP pass it through unchanged.

### Compare
`GET /review/compare` returns both subjects' signed media URLs, fps, duration and a lineage diff (field-wise
compare of the two lineage records). The web `CompareViewer` drives two `<video>` elements from one clock:
a master `requestVideoFrameCallback` loop sets the follower's `currentTime` to `frame / fps` when drift exceeds
half a frame; frame stepping seeks both to `(n ± 1) / fps`. Wipe uses a CSS clip-path on the top layer.
*Alternative:* render a combined compare video server-side. Rejected: costs a render per comparison.

### Frame comments
Frame number is canonical (time is derived from fps). Drawings are stored as simplified polylines in 0..1
coordinates, rendered on an SVG layer over the player. Comment-to-task calls the tasks service of
projects-and-board in-process (same permission check as its endpoint) and stores `task_id`.

### Client review
No-account links are owned here (people-and-roles' guest access covers client members with accounts, who
can also be given the link). A link stores only the sha256 of its token. Opening `/r/[token]` asks for a
name, then `POST /review-links/{token}/session` resolves the link through a `SECURITY DEFINER` function
`client_link_by_token_hash(hash)` (the company is not known yet), checks expiry and revocation, and sets an
HttpOnly cookie `studio_review` holding a session token bound to that link. Link-session requests run with
the link's company set and a principal `via=review_link` that can only read the deliverable's current round
and comment on its items; expiry and revocation are re-checked on every request. Sending a new round closes
the previous round and keeps the same link. Guest reads use a dedicated serializer
that omits lineage, prompts, costs and internal comments (comments with `client_round_id` null).

### Automatic checks
- Trigger: generation-core and takes-and-edits mark an output version complete; this change registers a
  completion hook that enqueues `review.framegrid` when the project has checks on.
- `review.framegrid` (render pool): ffmpeg samples `grid_frames` evenly spaced frames, tiles them into one
  labelled contact sheet (time under each tile), stores it as an asset. Keyframes skip this step.
- `review.judge` (llm pool): model gateway call with feature `review.judge`, the contact sheet as an image
  attachment, the rubric as text and a JSON schema output `{criteria:[{key,score,note,failed_tiles}],notes}`.
  Overall score is the weighted mean; pass when ≥ the rubric threshold and no critical criterion fails.
  Usable spans are the merged time ranges of tiles with no critical failure.
- Rubrics in this change come from a built-in file `studio/review/rubrics.yaml` (`keyframe-basics`,
  `take-basics`; gaze, identity, outfit, prop count, scale, morph), version 1. learning-loop's evals replace
  the source with the live company rubric version; the result already records rubric key and version.
- The model gateway gains `images: list[asset_id]` (additive; the CLI adapter passes files, the API adapter
  sends image blocks, the fake adapter records them).
*Alternative:* send every frame as a separate image. Rejected: one tiled sheet is cheaper and the judge sees
motion at a glance.

### Screens
- Take page (`/p/[id]/shots/[take]`): verdict panel (Approve, reason chips, note, "Reject and flag"),
  history, needs-a-look banner, auto-check card (score, criteria, usable spans, grid), comment layer.
- Review queue (`/p/[id]/review`): unreviewed and needs-a-look outputs by shot, likely failures first.
- Compare viewer: overlay opened from the take strip or queue (pick two).
- Deliverables (`/p/[id]/deliverables`, team mode only): list, rounds, link create/revoke, decisions.
- Guest review (`/r/[token]`): minimal chrome, items, player, comments, approve / request changes.
- Project settings → Review: keyframe gate (team mode only), automatic checks on/off, grid size.

## Risks / Trade-offs

- [Judge disagrees with people] → checks never decide; agreement is measured in learning-loop's evals.
- [Gate guard forgotten on a new gated action] → gated actions are listed in one registry; a test iterates the
  registry and calls each endpoint with an unsigned subject expecting 409.
- [Guest sees internal data through a generic serializer] → guest endpoints use their own response models;
  a test asserts no lineage, cost or internal comment field appears in any guest response.
- [ffmpeg not in the worker image] → the render worker image installs it; a health check reports it.
- [Snapshot jsonb grows] → lineage snapshots store preset text and reference asset ids, not media.

## Migration Plan

Additive migration; no existing rows change. Rollback drops the new tables and the gate guard call.

## Implementation notes

Recorded by the API session (ra1) where the build differs from or adds to the decisions above.

- **Subjects are a registry keyed by kind.** `review.subjects.register(kind, load, can_see, *, list_project,
  made_from, previous)`; kinds are limited to `keyframe`, `take`, `render`. This change registers
  `keyframe` (lineage snapshot from the keyframe's prompt parts, chips, references, locks, model, seed,
  settings and run). `take` is registered by takes-and-edits, which owns the takes tables; until then marks,
  comments, compare and checks simply have no take subjects. Review tables reference subjects by
  `(subject_kind, subject_id)`, never by a foreign key to takes.
- **Migration id `0008_1`** (roadmap numbering: takes 0007_x, review 0008_x), chained on the head at commit
  time (`0009_1`); takes-and-edits' `0007_1` was later chained on it. Columns added beyond the table above:
  `review_verdicts.via` (`ui`, `link`, ...), `review_marks.because_verdict_id`, `review_comments.author_name`
  (link sessions), `client_rounds.decided_by_session_id`, `auto_checks.notes` and `requested_by`,
  `project_review_settings.updated_by`.
- **Second SECURITY DEFINER function.** Besides `client_link_by_token_hash(bytea)`, link sessions are
  resolved before the company is known by `client_link_session_by_hash(bytea)`; both return only
  `(id, company_id)`, are executable by the app role only, and the hash is compared again in constant time.
- **Client link sessions** set the `studio_review` cookie HttpOnly, SameSite=Lax, `Secure` per
  `STUDIO_COOKIE_SECURE`, path `/api/review-link`. The general CSRF middleware only covers the account
  session cookie, so link requests that change state carry the session's own `X-CSRF-Token` (an HMAC of the
  session hash). Expiry, revocation and team mode are re-checked on every link request (410 `link_invalid`);
  anything outside the link's current round is 404.
- **Gate guard and the animate endpoint.** `gates.gated_action(...)` registers an action and
  `gates.require_open(db, auth, action, kind, id)` raises 409 `gate_blocked`. The call from the animate
  endpoint belongs to takes-and-edits: its `can_animate` check list (`studio/takes/policy.py`) runs
  `require_open` first, for the action `takes.animate` at `POST /api/keyframes/{id}/pairs/quote`. Review's
  tests cover the guard with a stand-in endpoint and through that real route (`test_review_e2e.py`).
- **8.1 is an API pytest** (`tests/test_review_e2e.py::test_review_loop_end_to_end`), as the orchestrator
  asked: seed, keyframe, gate blocks animate, director approves, takes from the mock provider, frame grid and
  fake judge, reviewer rejects with a reason, flag with lineage, and only the fake adapter called. The
  browser side of the loop is covered by the web sessions' Playwright runs (3.2, 6.3, 7.4).
- **Compare for guests.** A client member who can see both items gets the pictures and timing but an empty
  `diff`: the lineage holds prompts, presets and settings.
- **Comment to task** creates the task through projects-and-board's `create_task` (stage: the project's
  review stage, else generation, else the first), linked to the shot, with the comment text and a link in
  the notes; `review_comments.task_id` links back.
- **Model-call pictures (7.1).** The gateway already took `images=` (preproduction); this change limits them
  to the call's project, and for a call made for a person to a project that person can view.
- **Automatic checks.** Rubrics load from `studio/review/rubrics.yaml`; criteria are scored 0..1, a
  criterion fails below `fail_below` (0.5), the score is the weighted mean, and an output passes at
  `threshold` (0.75) with no critical criterion failing. Usable spans merge the tiles with no critical
  failure (a critical failure that names no tiles makes the whole take unusable). The `output_completed`
  subscriber runs in the storing transaction's thread, so it queues the check in its own transaction and
  the jobs retry until the output is stored. The frame grid uses ffmpeg/ffprobe directly (not takes-and-edits'
  ops module) and Pillow for the labelled sheet. Checks are on by default in the product; under
  `STUDIO_ENV=test` the default is off so other changes' tests that count a project's jobs see only theirs
  (`STUDIO_AUTOCHECK_DEFAULT=on|off` overrides; a project's own setting always wins). `review.judge` maps to
  agent-security's `auto_check.judge` policy.

### Web screens (raweb)

- **Routes.** The review queue is `/p/[id]/review`; every reviewable version opens at
  `/p/[id]/review/[kind]/[subjectId]` (keyframe or take): player with the comment layer, verdict panel and
  history, the keyframe gate box, the automatic check and compare. takes-and-edits has no take page yet
  (its task 9.1 builds the Takes tab), so this route serves as the take page; the Takes tab can link to it
  or embed the same components. Review settings are `/p/[id]/settings/review` (automatic checks, frames in a
  take's grid; the gate section only in team mode). Deliverables are `/p/[id]/deliverables` (team mode
  only, also in the rail). The guest page is `/r/[token]`, outside the app shell: no navigation, no ids
  of the project or other projects, `noindex` and `no-referrer`.
- **Keyframe box in the shot workspace.** The generation shot page shows a Review box for the keyframe in
  view (verdict, Animate with the gate, check, a link to the review page). Animate there asks
  takes-and-edits for a draft pair quote (`POST /keyframes/{id}/pairs/quote`); a free quote starts at
  once, a paid one opens generation's quote dialog. The gate state comes from `GET /review/keyframe/{id}`,
  so the button is disabled with its sentence before anyone clicks; a 409 `gate_blocked` from a stale page
  shows the same sentence inline, and any other refusal (e.g. no chosen keyframe) shows its message.
- **Frames.** A frame number is `floor(t × fps)`, clamped to the clip's last frame (an ended clip sits at
  its duration, one past the last frame). Seeking to frame n goes to the middle of the frame,
  `(n + 0.5) / fps`, not `n / fps`, so a decoder never lands on the frame before.
- **Compare** runs one clock on the longer clip; the other follows and is corrected when it drifts more
  than half a frame; a shorter clip holds its last frame. The wipe divider is a slider (drag or arrow keys).
- **Guest name prompt.** No route tells a guest whether a token is valid before a session exists, so a
  fresh visitor enters a name first and an expired or revoked link answers then ("This review link is no
  longer valid."); a returning visitor sees it at once. The browser keeps only a marker for which token it
  already named itself on; the session itself is the API's HttpOnly `studio_review` cookie.
- **Fixtures.** `/dev/review` (development only) shows CompareViewer and the comment layer over two
  fixture clips (`public/dev/review/take-a.webm`, 3.0 s, and `take-b.webm`, 2.0 s, both 24 fps) for frame
  stepping and wipe tests at frame counts mock takes do not reach.
- **E2E judge replies.** The fake adapter keys canned replies by feature only, and the judge's schema
  differs per rubric (take-basics adds `morph`), so the worker reads a runtime reply file and each test
  copies in the keyframe or take reply it needs (`e2e/review-helpers.ts`).

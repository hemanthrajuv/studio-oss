# Studio: Technical Guide

Studio is being rebuilt as a multi-user service. The first change (`openspec/changes/foundations`)
lays the ground every feature stands on: accounts, tenant isolation, background jobs, media storage,
model calls and the web shell. The original single-user app is kept in `prototype/` as reference
(see [The prototype](#the-prototype) below).

## Layout

| Path | What it is |
|---|---|
| `apps/api/` | Python 3.12 service, package `studio` (FastAPI, SQLAlchemy 2, Alembic), managed with `uv` |
| `apps/api/studio/auth/` | sign-up, sign-in, sessions, CSRF and Origin checks |
| `apps/api/studio/tenancy/` | companies, organisations, projects |
| `apps/api/studio/db/` | engine, tenant context, models, Alembic migrations |
| `apps/api/studio/jobs/` | Postgres job queue, worker, server-sent progress |
| `apps/api/studio/media/` | object store (local disk or S3-compatible), uploads, signed URLs |
| `apps/api/studio/llm/` | model gateway: `claude_cli`, `anthropic` and `fake` adapters |
| `apps/web/` | Next.js (App Router, TypeScript); proxies `/api/*` to the API |
| `apps/web/src/components/` | design system ported from the design mock |
| `apps/web/src/lib/api/` | generated API types (`schema.d.ts`) and the fetch client |
| `deploy/compose.yaml` | Postgres, API, workers and web in Docker |
| `packs/` | content packs (empty until later changes) |
| `openspec/` | specs and changes; `openspec/config.yaml` holds the binding decisions |
| `prototype/` | the old single-user app, reference only |

## Run it with Docker (one command)

Needs Docker with Compose v2 or later.

```bash
cp deploy/.env.example deploy/.env        # then fill in the three secrets (openssl rand -hex 32)
docker compose -f deploy/compose.yaml --env-file deploy/.env up -d --build
```

Open http://localhost:3480 and sign up. The API runs `alembic upgrade head` before it accepts
requests, so the schema is always current. Health: `curl http://localhost:3480/api/health`.

Sample data: a demo account `demo@studio.local` and one project with a placeholder image drawn in
code (no film stills). The first run prints the password (to choose it, add
`-e STUDIO_SEED_PASSWORD=...` after `exec`); running it again changes nothing.

```bash
docker compose -f deploy/compose.yaml --env-file deploy/.env exec api python -m studio.seed
```

Stop with `docker compose -f deploy/compose.yaml --env-file deploy/.env down` (add `-v` to delete
the database and media volumes).

The web app is published on `127.0.0.1` only. Postgres and the API are reachable only inside the
compose network. If you open the app at a different address, set `STUDIO_PUBLIC_URL` to it: the
API rejects state-changing requests whose `Origin` is not that address.

## Run it for development

The API and web run on your machine; Postgres runs wherever `STUDIO_DATABASE_URL` points (for the
core team, the dev box through an SSH tunnel on `127.0.0.1:55440`).

```bash
cp .env.example .env              # repo root; fill in the database URLs and secrets
make dev-api                      # migrates, then serves the API on http://localhost:8000
make dev-web                      # web on http://localhost:3000, /api proxied to the API
make worker                       # background jobs (pools llm, gen, render)
make seed                         # migrates, then adds the demo account and sample project
```

`make dev` prints the same three terminals. First time only: `cd apps/web && pnpm install`.

The API and worker need `ffmpeg` and `ffprobe` (version 7 or later) on the `PATH` for takes, proxies,
timeline renders and deliveries: `brew install ffmpeg` on macOS, `apt-get install ffmpeg` on Debian 13
(the Docker image installs it). `STUDIO_FFMPEG` / `STUDIO_FFPROBE` point at other binaries.

Language-model jobs use the `claude` CLI where it is signed in, or the Anthropic API when
`ANTHROPIC_API_KEY` is set. Containers have no `claude` CLI, so without a key run the llm pool on
your machine: `make worker-llm`.

## Tests

```bash
make test                         # API suite (pytest) against the test database only
cd apps/web && pnpm build         # type-checks and builds the web app
cd apps/web && pnpm exec playwright install chromium   # once
apps/web/scripts/e2e-api.sh      # API + worker for the flows (test database, fake model, automatic checks on)
cd apps/web && pnpm test:e2e      # Playwright, in another terminal
```

Tests never call a real language model: `STUDIO_ENV=test` forces the fake adapter.

## API types

The web app's types are generated from the API's OpenAPI document. After changing an API route:

```bash
make gen-api                      # or: cd apps/web && pnpm gen:api  (API must be running)
cd apps/web && pnpm gen:api:check # fails if src/lib/api/schema.d.ts is stale
```

## Environment variables

Read from the repo-root `.env` by the API (prefix `STUDIO_`), or from the environment.

| Variable | Default | Meaning |
|---|---|---|
| `STUDIO_ENV` | `dev` | `dev`, `test` or `prod`. `test` uses the test database and the fake model adapter. |
| `STUDIO_DATABASE_URL` | `postgresql+psycopg://studio@127.0.0.1:55440/studio` | owner role: migrations and job claims |
| `STUDIO_TEST_DATABASE_URL` | none | test database (required for `make test`) |
| `STUDIO_APP_DB_PASSWORD` | none | password of the `studio_app` role the API and workers use (row-level security applies) |
| `STUDIO_APP_DATABASE_URL` | derived | full URL for the app role, instead of the password |
| `STUDIO_SECRET_KEY` | dev-only value | signs media URLs; required when `STUDIO_ENV=prod` |
| `STUDIO_APP_ORIGIN` | `http://localhost:3000` | the address the browser uses, checked against `Origin` (comma-separate several) |
| `STUDIO_COOKIE_SECURE` | auto | secure cookie; on by default when the origin is https |
| `STUDIO_OBJECTS_BACKEND` | `local` | `local` or `s3` |
| `STUDIO_OBJECTS_ROOT` | `data/objects` | folder for the local backend |
| `STUDIO_OBJECTS_BUCKET`, `_PREFIX`, `_ENDPOINT`, `_REGION` | `studio` | S3-compatible store (credentials from the standard `AWS_*` variables) |
| `STUDIO_MAX_UPLOAD_BYTES` | 536870912 | upload size limit (512 MB) |
| `STUDIO_LLM_ADAPTER` | `auto` | `auto`, `claude_cli`, `anthropic` or `fake` |
| `ANTHROPIC_API_KEY` | none | enables the `anthropic` adapter |
| `STUDIO_SEED_PASSWORD` | generated | password the seed command gives the demo account |
| `STUDIO_MAIL_BACKEND` | `console` | `console` (dev: the message is logged), `smtp`, or `fake` (tests; forced when `STUDIO_ENV=test`) |
| `STUDIO_SMTP_URL` | none | for `smtp`: `smtp://user:pass@host:587?starttls=1`, or `smtps://user:pass@host:465` |
| `STUDIO_MAIL_FROM` | `Studio <studio@localhost>` | sender of invitation emails |
| `STUDIO_API_URL` (web) | `http://127.0.0.1:8000` | where Next.js proxies `/api/*`; read when the web app is built and started |

`deploy/.env` (for compose) needs only `POSTGRES_PASSWORD`, `STUDIO_APP_DB_PASSWORD` and
`STUDIO_SECRET_KEY`; `STUDIO_WEB_PORT` and `STUDIO_PUBLIC_URL` are optional.

## How the pieces fit

- **One origin.** The browser only talks to the web app; Next.js rewrites `/api/*` to FastAPI, so
  the session cookie is first-party and there is no CORS.
- **Sessions.** argon2id passwords; an HttpOnly, SameSite=Lax cookie `studio_session` (30 days,
  sliding). Every unsafe request carries `X-CSRF-Token` from `GET /api/auth/me`, and a foreign
  `Origin` is refused.
- **Tenancy.** Every tenant table has `company_id` and a row-level-security policy. Each request
  runs `SET LOCAL app.company_id` as the `studio_app` role, which cannot bypass RLS.
- **Jobs.** Rows in `jobs`, claimed with `FOR UPDATE SKIP LOCKED` by workers per pool
  (`llm`, `gen`, `render`), with leases, retries and backoff. Progress is written to `job_events`
  and streamed to the browser over SSE (`/api/jobs/{id}/events`).
- **Media.** Objects are stored under `{company}/{project}/{asset}`; the browser gets signed URLs
  (`/api/media/...`) that expire within an hour.

## People, roles and permissions

Every member of a workspace has one of seven roles: owner (O), producer (P), director (D), artist (A),
editor (E), reviewer (R) and client (C). A person can also hold a different role on one project
(`project_members`); there it replaces their workspace role. Every protected route names a permission
in `require("...")` (`studio/deps.py`); the role is read from the database on each request, so a
change applies on the person's next click. A missing permission answers 403
`{"detail": ..., "error": "forbidden", "permission": ...}`; a client asking for a project they hold no role on gets 404.

The table lives in `studio/people/permissions.py`:

| Permission | O | P | D | A | E | R | C |
|---|---|---|---|---|---|---|---|
| `workspace.manage` (rename, delete) | ✓ | | | | | | |
| `members.view` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | |
| `members.manage` (invite, change role, remove; never owner) | ✓ | ✓ | | | | | |
| `members.manage_owners` | ✓ | | | | | | |
| `projects.view` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓¹ |
| `projects.create` | ✓ | ✓ | ✓ | | | | |
| `projects.edit` (title, settings) | ✓ | ✓ | ✓ | | | | |
| `projects.delete` | ✓ | ✓ | | | | | |
| `content.edit` (write and revise work items) | ✓ | ✓ | ✓ | ✓ | ✓ | | |
| `content.approve` (approve versions, gates) | ✓ | ✓ | ✓ | | | | |
| `generation.run` (start paid or GPU work) | ✓ | ✓ | ✓ | ✓ | ✓ | | |
| `comments.create` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓¹ |
| `shares.manage` | ✓ | ✓ | | | | | |
| `spend.view_all` | ✓ | ✓ | | | | | |
| `spend.view_own` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | |

¹ clients: only on projects they hold a role on, and only on items shared with them.

**Adding a permission** (later changes). Register it at import time in your own module and name it in
your routes; never compare roles yourself (a test fails if a module outside `studio/people` does):

```python
from studio.people.permissions import Role, register

BUDGET_EDIT = register("budget.edit", (Role.owner, Role.producer), "Change a project's budget.")

@router.patch("/projects/{project_id}/budget")
def edit_budget(project_id: uuid.UUID, auth: Annotated[Auth, Depends(require(BUDGET_EDIT))]): ...
```

Registering a name twice fails at start. The test that walks every permission against every role
picks new permissions up by itself. The web app never decides from roles either: it asks
`GET /api/me/permissions?project_id=` through the `useCan(permission, projectId?)` hook
(`apps/web/src/lib/session/useCan.ts`) and only hides what the server would refuse anyway.

**Shareable item types** (guest access). A client sees only items shared with them. A change whose
items a client may see registers its item type at import time with a function telling whether an
item exists in a project (so `POST /api/projects/{id}/shares` can refuse items from elsewhere), and
filters its list and get handlers through `shares.visible`, which returns every id for non-clients and
only the shared, unrevoked ones for clients:

```python
from studio.people import shares
from studio.people.item_types import register_item_type

SHOT = register_item_type("shot", lambda db, project_id, item_id: ...)  # -> bool

seen = shares.visible(db, auth, project_id, SHOT, [s.id for s in rows])
rows = [s for s in rows if s.id in seen]
```

This change registers `asset` (`studio/people/item_types.py`).

**Solo and team.** `GET /api/auth/me` returns `workspace.team`: true when the workspace has more than
one member or a pending invitation. The web app shows Team, Spend by person and other team-only
screens only then; a solo maker sees only "Invite people" in Settings. The API behaves the same in
both modes.

**Invitations and mail.** Invitations go by email or as a link (`/invite/{token}`), carry a role and
optionally a project, expire (7 days by default) and can be revoked; only a hash of the token is stored.
Email is sent by the `mail.send` job (pool `llm`) through the mailer chosen by `STUDIO_MAIL_BACKEND`
(see the environment table); the inviter always gets the link to copy too, so a failed mail job
(visible in the job list) never loses an invitation.

**Usage and spend.** Every model call (and, later, every generation or render run) adds an
append-only `usage_events` row naming the person, project, provider, model, cost in USD and GPU
seconds; corrections are new negative rows. `GET /api/spend` groups it by person, project or model,
`GET /api/spend.csv` exports the rows behind a report, and `GET /api/me/usage` shows a member their own.

## Writing stages: briefs, packs and read-aloud

The premise and script stages (development-stages) port the prototype's writing craft and rules onto
the new stack. Code: `apps/api/studio/writing/` (document engine, briefs, packs) and
`apps/api/studio/readaloud/` (paragraph splitter, voice adapters, reading jobs). Web:
`apps/web/src/components/writing/` and the routes under `apps/web/src/app/(app)/p/[projectId]/(writing)/`
(`/p/{id}/brainstorm`, `/premise`, `/script`, `/facts`).

### Brief files

The prompt texts live in `apps/api/studio/writing/briefs/*.md`, one file per brief. Each starts with
front matter (`id`, `version`, `ported_from`) and is rendered with `str.format` placeholders only (a
literal brace is written `{{` / `}}`). Every run stores its rendered system and task prompts once in
`prompt_snapshots` (deduplicated by sha256), and every version and critique's `lineage` names the
snapshot, the brief ids and versions, the rubric id and version, the model and the inputs it used.
Change a brief's text → bump its `version`. The learning-loop change later moves these into the prompt
library under the same ids.

| File | Brief |
|---|---|
| `briefs/system.md` | house rules for every writing run ("You are the writing department…") |
| `briefs/facts.md` | the film's facts block (TRUE / DECIDED / OPEN ON PURPOSE) |
| `briefs/facts_rule.md` | the `=== FACTS ===` tail every premise, draft and critique ends with |
| `briefs/notes.md` | the open notes block ("These notes come first…") |
| `briefs/premise.md` | premise shape and its idea / script / revise variants, plus the chosen logline |
| `briefs/loglines.md` | the logline brainstorm (new, structured output) |
| `briefs/script_format.md` | Fountain rules and the `=== CHANGES ===` tail |
| `briefs/script_draft.md`, `briefs/script_revise.md` | first draft and revision |
| `briefs/critique.md` | critique sections, also used as the JSON-schema field descriptions |

### Port map

| Prototype | New home |
|---|---|
| `prototype/server/briefs.py` `system()`, `FACTS_RULE`, `_notes()`, `facts_block()` | `briefs/system.md`, `facts_rule.md`, `notes.md`, `facts.md` |
| `briefs.py` `PREMISE_SHAPE`, `premise()` | `briefs/premise.md` |
| `briefs.py` `SCRIPT_FORMAT`, `script_draft()`, `script_revise()` | `briefs/script_format.md`, `script_draft.md`, `script_revise.md` |
| `briefs.py` `CRITIQUE_SHAPE`, `critique()` | `briefs/critique.md` and the critique JSON schema |
| `prototype/server/films.py` `Store` (append-only versions, `based_on`, approvals, notes, rounds, revision colours, status) | `apps/api/studio/writing/docs.py` |
| `films.py` `GATES` (Gate A, Gate B) | `apps/api/studio/projects/checklists/premise.yaml`, `script.yaml` |
| `prototype/server/tts.py` (voice server contract, batches of four) | `apps/api/studio/readaloud/voices.py`, `jobs.py` |
| `prototype/web/text.js` `markdown()`, `fountain()` | `apps/web/src/lib/writing/markdown.ts`, `fountain.ts` (blocks with source lines, no HTML strings) |
| `prototype/web/app.js` `ListenBar` | `apps/web/src/components/writing/ReadAloud.tsx` |
| private craft notes (storycraft, audience-psychology, hooks-retention skills) | not copied: `packs/story-craft/` is written fresh, with sources |

### Pack layout

The writing stages read two starter packs with a minimal reader (`apps/api/studio/writing/packs.py`)
until learning-loop's general pack loader lands. A pack is a folder under `packs/` (or
`$STUDIO_PACKS_ROOT`):

```
packs/story-rubric/
  pack.yaml      id, version, name, licence (CC-BY-4.0), description, files, sources
  rubric.yaml    id, version, pass_mark (0.70), scale, criteria[{id, name, question, guidance, weight, source}]
packs/story-craft/
  pack.yaml      id, version, name, licence, description, files, sources
  premise.md     craft notes given to premise runs
  script.md      craft notes given to draft and revision runs
  critique.md    craft notes given to critique runs
```

The API checks both packs at start-up and refuses to start, naming the missing path, when a required
file is absent. Every critique is scored against every criterion in `rubric.yaml` (0 to 1 each, weighted
mean, `passed = total >= pass_mark`) and records the rubric id and version.

### Read-aloud voice settings

Every premise, script and critique can be read aloud. The server splits the document into paragraphs
(`readaloud/split.py`: Markdown blocks, or one Fountain element per paragraph with a cue spoken with its
dialogue; short pieces are merged into the next). Each paragraph carries its source line range, and the
web document views tag their blocks with the same lines (`data-lf` / `data-lt`), so the player highlights
by line. `POST /api/projects/{id}/readings {doc_type, doc_id, start | start_line}` returns the paragraphs,
the voice and, for a voice server, the reading job.

| Variable | Default | Meaning |
|---|---|---|
| `STUDIO_VOICE_ADAPTER` | `auto` | `auto`, `browser`, `http` or `fake`; `auto` is `http` when `STUDIO_VOICE_URL` is set, else `browser` |
| `STUDIO_VOICE_URL` | none | base URL of a self-hosted voice server with the prototype's contract (`POST /voice`, `POST /speak_batch`) |
| `STUDIO_VOICE_INSTRUCT` | a calm narrator | the voice description sent when the server designs the voice |
| `STUDIO_VOICE_LANGUAGE` | `English` | language passed to the voice server |
| `STUDIO_VOICE_TIMEOUT_SECONDS` | `600` | how long one batch may take |

- **browser** (default, no setup): the web app speaks with the browser's `speechSynthesis` at the
  person's speed; no job runs.
- **http**: a `readaloud.voice` job (pool `gen`) voices from the start paragraph in batches of four,
  caches each WAV as an asset keyed by voice and exact text (`tts_cache`), and emits a `voiced` job
  event `{index, url, cached}` per paragraph, read over `/api/jobs/{id}/events`. Starting another
  reading cancels the person's previous one; voiced paragraphs stay cached. Voice time is recorded as
  usage with cost 0 and its GPU seconds. If the server fails, the player says so and offers the
  browser voice.
- **Speed** (0.5× to 2×) is kept on the account: `GET /api/readaloud/config` returns it and
  `PATCH /api/me/settings {read_speed}` saves it, so it follows the person to any device.

## Projects, stages, gates and the board

A project is made from a template: an ordered list of stages, each with a **kind**, a display name, a
gate (`"Gate A"`, `"Sign-off"`, `"Picture lock"` or none) and an approver (a role or one member). The
kinds are a closed list in canonical order (`studio/projects/kinds.py`): `premise`, `script`,
`breakdown`, `preproduction`, `music`, `references`, `generation`, `review`, `edit`, `delivery`.
Features always find "their" stage by kind, never by name or position: a project may rename, remove
and reorder its own stages. The four built-in templates (short film, ad, music video, episode) are YAML
in `studio/projects/templates/`; house templates are rows in `project_templates`. At creation the
template's stages and the current checklists are copied into `project_stages`, so later edits to a
template or a checklist never reach running projects.

**Checklists per kind.** A stage kind's default gate checklist is the data file
`studio/projects/checklists/<kind>.yaml` (a list of strings, or `checks: [...]`), shipped by the change
that owns the stage (development-stages ships `premise` and `script`). A kind without a file gets an
empty checklist. `catalog.load_checklist(kind)` reads it.

**Registries** (`studio/projects/registry.py`). A change that owns a stage kind registers, at import
time, what this change cannot know:

| Registry | Signature | Used for |
|---|---|---|
| `registry.gate_requirement(kind)` | `fn(db, project) -> list[str]` | unmet requirements, shown on the gate panel and enforced when passing ("The premise needs an approved version.") |
| `registry.gate_snapshot(kind)` | `fn(db, project) -> {item_ref: version}` | the item versions a pass approves (stored on `gate_passes.approved_versions`) |
| `registry.current_versions(kind)` | `fn(db, project) -> {item_ref: version}` | what is approved now; when it differs from the pass's snapshot the gate shows "needs a look" |
| `registry.next_steps(kind)` | `fn(db, project, principal) -> list[registry.Step]` | feature next steps for the desk while that stage is current |
| `registry.stage_items(kind)` | `fn(db, project) -> list[str]` | the work a stage holds, named when its removal is refused |

Item refs are `"<item_type>:<id>"`. Several functions may register for one kind; their results are
concatenated or merged. `registry.isolated()` lets tests register fakes and restores the registries.

```python
from studio.projects import registry

@registry.gate_requirement("premise")
def premise_ready(db, project) -> list[str]:
    return [] if approved_premise(db, project.id) else ["The premise needs an approved version."]

@registry.next_steps("premise")
def premise_steps(db, project, principal) -> list[registry.Step]:
    return [registry.Step("Review premise draft", f"/p/{project.id}/premise")]
```

**Gate enforcement.** Before writing work that belongs to a stage, call
`gates.require_passed(db, project_id, kind)` in the service layer. It finds the nearest earlier gated,
non-removed stage (by canonical kind order when `kind` is not in the project) and raises `GateClosed`,
answered as 409 `{"error": "gate_closed", "gate": "Gate A", "stage_id": ...}`, unless its latest pass
stands. A stage's own gate never blocks work inside it. Passing needs the approver (or an owner), no
unmet requirements, and every box ticked or `anyway` with a reason (409 `open_checks` lists the open
boxes). Reopening closes later stages to new work and deletes nothing.

**Activity.** `activity.record(db, principal, project_id, verb, item_type, item_id, summary, data=None)`
is the only writer of the append-only `activity` table (the app role has INSERT and SELECT only). Call
it in the same transaction as every change to a project's content, stages, gates, tasks, members,
shares or budget; a coverage test walks every mutating route under `/projects/{id}` and fails if one
writes no row. `via` comes from the principal (app, copilot, token, system). Register how an item type
links from the log with `activity.register_link(item_type, fn)`, where
`fn(db, project, ids) -> {id: (title, url, removed)}`; ids missing from the result show as removed, and
the entry stays readable.

**Budgets.** Budgets are append-only rows per project and per stage (`studio/projects/budgets.py`); the
latest row is the current plan, so history is kept. `usage.record(..., stage_kind=...)` attributes spend
to the project's stage of that kind (spend with no stage shows as "Other"). Before quoting a paid run,
call `budgets.check(db, project_id, stage_kind, credits=..., gpu_hours=...)`. It answers
`{remaining: {credits, gpu_hours}, would_exceed, by: {metric: overrun}, exceeds: {metric: "project"|"stage"}}`
against the tighter of the project's and the stage's plans (`None` = no budget). After each usage entry,
crossing 80% and 100% of a budget is stored once per threshold in `budget_alerts`, notifies the
project's producers and owners, and puts a warning on the desk.

**End-to-end fakes.** `STUDIO_E2E_FAKES=1` (refused when `STUDIO_ENV=prod`, see
`studio/projects/e2e_fakes.py`) replaces every premise gate requirement with "Fake requirement: project
title contains [hold]", so the web tests can hold and release Gate A without writing a premise.

**Web.** Stage pages live under `/p/{id}/{kind}` inside the project layout
(`apps/web/src/app/(app)/p/[projectId]/layout.tsx`, `useProject()` for the project and its stages) and
embed the shared gate panel:
`<GatePanel projectId={id} stageKind="premise" onChange={reload} onState={setGate} refreshKey={n} />`
(`apps/web/src/components/board/GatePanel.tsx`).

## Review and approval

`apps/api/studio/review/` (mounted by `review/setup.py`; web pieces in `apps/web/src/components/review/`).
People judge keyframes and takes; checks only advise.

**Subjects.** Everything here names an output version as `(kind, id)`, resolved through a registry in
`review/subjects.py`: `subjects.register(kind, load, can_see, *, list_project=, made_from=, previous=)`.
Review registers `keyframe`; takes-and-edits registers `take` (`studio/takes/subjects.py`) and delivery
registers `render` (`studio/delivery/routes.py`). A `Subject`
carries project, shot, media, fps, duration, source keyframe and a lineage snapshot (prompts, presets,
references, model, seed, settings). Review tables never hold a foreign key to a subject.

**Verdicts and flags.** `POST /api/review/{kind}/{id}/verdict` appends to `review_verdicts`
(approved, or rejected with a fixed reason code from `verdicts.REASONS`; `other` needs a note). A rejection
writes a `review_flags` row with a copy of the lineage. Rejecting a keyframe that was approved marks what was
made from it "needs a look" (`review_marks`); approving it again clears them. `GET /api/projects/{id}/review-queue`
lists unreviewed and needs-a-look versions, "likely fails" first, then in film order; `GET /api/projects/{id}/flags`
lists flags. Hooks: `review.events.on("verdict_recorded" | "flag_created" | "check_finished", fn)`, fired
after commit.

**Gates.** `gates.gated_action(name, gate, method=, path=)` registers an action and
`gates.require_open(db, auth, name, kind, id)` refuses it with 409 `gate_blocked` (gate, subject, version,
approver) until the gate's approver has approved that exact version. A gate is on unless its rule turns it
off. The one gate today is
`keyframe_before_animate`, called from takes-and-edits' animate check (`studio/takes/policy.py`, action `takes.animate`). Approver:
the rule's user or role (`PUT /api/projects/{id}/review-gates`), else the generation stage's approver, else
an owner of the workspace (a project-level owner role does not count).

**Compare and comments.** `GET /api/review/compare?a=kind:id&b=kind:id` gives both versions with signed
media and the lineage fields that differ (empty for clients). Comments are pinned to a frame and a point in
0..1 coordinates, with drawings, threads and resolve; `POST /api/comments/{id}/task` makes a board task tied
to the shot.

**Client review links** (team mode only, else 404). A deliverable holds rounds of versions; a link
(`POST /api/deliverables/{id}/links`, 14 days by default, at most 90, `DELETE /api/client-links/{id}` revokes)
is shown once and stored as a sha256. The guest page `/r/{token}` opens a link session through
`POST /api/review-links/{token}/session` (`studio_review` cookie on `/api/review-link`, 30 days, HttpOnly,
SameSite=Lax, Secure per `STUDIO_COOKIE_SECURE`, else when `STUDIO_APP_ORIGIN` is https). The link's expiry,
revocation and team mode are checked on every request, and the guest sees only the current round
(`GET /api/review-link/round`), its own comments and one decision per round.

**Automatic checks.** When a keyframe or take is stored (`generation.events.output_completed`) and the
project has checks on, review queues an `auto_checks` row and its jobs:

| Job kind | Pool | Does |
|---|---|---|
| `review.framegrid` | render | ffmpeg samples the project's `grid_frames` (4–25, default 9) frames of a take into one contact sheet with times; each tile's time snaps down to a frame boundary and never past the last frame |
| `review.judge` | llm | model gateway call (feature `review.judge`) with the sheet or keyframe picture and the rubric; scores, pass, usable spans |

The built-in rubrics are `apps/api/studio/review/rubrics.yaml` (`keyframe-basics`, `take-basics`, v1); once
a company makes its own rubric version live (learning-loop, `studio.learning.evals`), checks use that one,
and each check records the rubric key and version it used. The score is the
weighted mean of 0..1 criteria; a version passes at the rubric's threshold with no critical criterion
failing, and usable spans are the tile ranges with no critical failure. A check never writes a verdict.
`GET`/`POST /api/review/{kind}/{id}/autocheck` reads or re-runs one; `PUT /api/projects/{id}/review-settings`
turns checks on or off and sets the grid size. Checks are on by default, but off when `STUDIO_ENV=test`
(`STUDIO_AUTOCHECK_DEFAULT=on|off` overrides). `STUDIO_JUDGE_MODEL` picks the judge model (default: the
writing model). Pictures sent to a model must belong to the call's project.

**Permissions** (`review/perms.py`): `review.verdict` (owner, producer, director, reviewer),
`review.queue.view` (team), `review.gates.manage` and `review.clients.manage` (owner, producer),
`review.autocheck.run` (owner, producer, director, reviewer). Comments use `comments.create`; comment to
task uses `tasks.edit` (and `tasks.assign` to give it to someone else).

**Tests.** `cd apps/api && uv run pytest tests/test_review_*.py`; `tests/test_review_e2e.py` runs the whole loop
through the real routes (gate on animate, takes from the mock provider, check with the fake judge, reject, flag
with lineage). The web flows are `apps/web/e2e/review.spec.ts`
(run with `STUDIO_AUTOCHECK_DEFAULT=on` and the replies file named in `e2e/review-helpers.ts`).

## Agent tools, API tokens and MCP (copilot-and-mcp)

The copilot and the MCP server have no endpoints of their own to act through: every tool is a public API
operation that opted in with an `x-agent-tool` tag, and every call is replayed through the same FastAPI app
as the person (`studio.agent.dispatch`), so `require()`, gates, caps, row-level security and the activity
log apply exactly as for a button.

### Making an operation an agent tool

Add `openapi_extra` with an `x-agent-tool` entry to the route decorator. A real example
(`apps/api/studio/projects/tasks.py`):

```python
@router.post("/tasks/{task_id}/move", openapi_extra={"x-agent-tool": {"name": "move_task", "kind": "write", "summary": "Move task {task_id} to stage {stage_id}"}}, response_model=TaskOut)
```

- `name`: unique, snake_case; what Claude and the copilot call.
- `kind`: one of agent-security's tool kinds: `read`; `write` (create or change); `delete`; `approve`;
  `reject`; `gate` (pass or reopen a gate); `spend` (saying yes to a quote: only `approve_quote`). Reads run at
  once; the copilot only proposes the others (the person confirms a card); MCP clients run them when the
  token's scopes allow, and the client asks the person first for destructive kinds.
- `summary`: one plain line for the action card, formatted with the call's arguments (`{task_id}`).
- `"quote": True` for an operation that makes a quote and spends nothing (keyframes, animate); the copilot
  shows the price and confirming it calls `approve_quote`.
- The tool's input is the path and query parameters plus the JSON body's fields, flattened; its output is
  the 2xx response model. Name request and response models distinctly (tests/test_openapi_names.py).

The catalogue is read from `/api/openapi.json` at start (`studio.agent.catalogue`); tests/test_agent_tools.py
checks every tool maps to a public operation and that the required set exists.

Never tag: `/auth/*`, `/tokens/*`, `/copilot/*`, `/members/*`, `/shares/*`, `/packs/reload` (the catalogue
refuses them at start), nor anything a token may not do (`studio.tokens.scopes.TOKEN_DENIED`).

### Permissions, scopes and tokens

A new permission must be placed in `studio.tokens.scopes`: `SCOPE_OF` (read, write, generate or review) or
`TOKEN_DENIED`. tests/test_tokens.py walks the registry and fails otherwise. A token request needs the owner's
current role *and* the permission's scope; a route that names no permission is closed to tokens unless it is
a `read` agent tool or marked `token_open`. Tokens: `stu_` + 43 base62 characters, sha256 stored, shown once;
Authorization header only; a session cookie with a bearer token is 400; a project-bound token gets 404
elsewhere. The MCP endpoint is `/api/mcp` (Streamable HTTP, stateless, JSON responses); see docs/mcp.md.

| Variable | Default | Meaning |
|---|---|---|
| `STUDIO_COPILOT_MODEL` | `claude-sonnet-5-5` | the model the copilot answers with |

## Adding an agent (agent-security)

Anything that sends text to a model is an agent, and needs these four things. The threat model is
docs/security/agent-threat-model.md; the threats as data are docs/security/agent-threats.yaml.

1. **A policy entry** in `studio.agent.policy` (`_ALL`), and its feature in the feature → agent map if the
   caller passes `feature=`. A job agent has no tools and no writes of its own; give it only the egress
   profiles and model-side web tools it needs. The research agent's real entry:

   ```python
   _job("references.research", group="research", fetch_profiles=("reference-image",),
        model_web_tools="search+fetch", max_steps=1,
        description="Research with web search and fetch on the research domain allowlist; findings stay proposed."),
   ```

   Its `group` is what an owner pauses. A call naming an agent without a policy is refused before any model
   is reached; tests/test_agent_features.py fails on a call site whose feature maps to no policy.
2. **`Untrusted` parts.** Pass `prompt=` as a list: Studio's own instructions as strings, and anything a
   person, an upload, a page or a tool wrote as `Untrusted(text, source="…")` (`studio.llm.untrusted`). The
   writing builders show the pattern (`studio.writing.prompts`: `_untrusted`, `_task`, `film_context`). Never
   put project text in `system=`. A structured answer gets an `untrusted_instructions_seen` field; when it
   is not empty the job gets a `warning` event. A new model job kind fails tests/test_untrusted_canary.py
   until it has a canary case there (or a written reason).
3. **An egress profile.** Server-side fetches go through `studio.net.safe_fetch.fetch(url, profile,
   audit=…)` with a profile from `studio.net.egress.PROFILES` that the policy lists; refusals are audited as
   `fetch_refused`. Model-side web tools: `gateway.complete(..., web=True,
   allowed_domains=egress.research_domains(company_id))`, given only to agents whose policy has
   `model_web_tools`. A URL the model proposes is checked with `egress.exfiltration()` before it is fetched.
   No module outside `studio/net/`, the provider clients and the model adapters may import an HTTP client
   (tests/test_egress.py).
4. **A red-team case.** Add the agent's attack to `STARTER` in `studio.agent.redteam`, with the threat ids
   it covers, the outcome inside Studio, a compliant recorded answer and the test that shows it; then
   `python -m studio.agent.redteam add` appends it to the library's `redteam` eval set. `library check`
   fails while a threat has no case; `make test` runs every case's check and names a failing case.

Rate and spend limits, the audit log and the kill switch apply through the gateway and the guard
(`studio.agent.guard`) without further work.

## The learning loop (learning-loop)

Rejections become prompt fixes that are tested before they go live, and model picks follow the team's
verdicts. Code: `apps/api/studio/learning/` (mounted by `learning/setup.py`), `apps/api/studio/prompts/`, the
shipped library in `library/` (see `library/README.md`) and the craft packs in `packs/` (see
`packs/README.md`). The loop end to end, on the mock provider and the fake adapter, is
`apps/api/tests/test_learning_loop.py`.

**Packs and the craft index.** `packs_loader.py` validates `packs/` at start and on `POST /packs/reload`,
rebuilds `pack_entries` and `packs_installed` in one transaction, skips a bad pack (named in `/health`) and
fills generation's preset chips. `pack_routes.py` serves `/packs`, `/packs/{name}/entries/{id}` and
`/packs/search` (Postgres full-text).

**Prompts by key.** Feature code gets prompt text only through `prompts.resolve(db, company, key)`: the
company's live version (or a pinned one), with text from the library file or `company_prompt_versions`.
`prompts.stamp(db, "keyframe"|"take", id, p)` records the version on an output, and
`gateway.complete(prompt_version_id=...)` on `model_calls`. Generation does not resolve a library key yet.
`library_service.py` is the library as a company sees it (versions, labels, stats, candidates, promote, roll
back); `prompt_routes.py` serves it by key. `sync.py` brings each company up to date with the library file.

**Traces.** `tracer.py` opens one trace per claimed job (the trace id is the job id) with spans for steps,
model calls, generations, judges and people. `links.py` ties an output to its run's trace and marks the
generation span a rejection or failed check flags. `trace_routes.py` serves `/traces` (`traces.view`), limited
to the projects the caller can see.

**Rejection clusters and suggested fixes.** `clusters.py` puts each review flag in its (reason, prompt)
cluster when the flag is created, and counts the arena's "both bad" votes alongside it. A cluster's stage
(flagged, suggested, candidate, evaluated, live) is derived, not stored. `patterns.py` asks the model for a
fix, with the flags' notes and the cited pack entries as untrusted input, and turns it into a candidate
version. `feedback_routes.py` serves `/feedback/clusters`.

**Rubrics and evals.** `evals.py` holds rubrics and scoring (`evals.score` through the gateway).
`evalruns.py` holds eval sets and cases, the quote (`POST /evals/quote`), the run (`POST /evals/runs`) and
its result: the candidate wins with a higher mean and at least as many passes. A version may be promoted
only after it wins on the live rubric. `eval_routes.py` serves `/rubrics`, `/eval-sets` and `/evals/runs`.

**Model picks.** `model_picks.py` matches a shot to a scenario from its shot-plan fields and ranks models
by blending each model's benchmark prior with the team's approval rate. The team's weight grows with votes,
to 70% at 150. Licence fit for the project's use is checked, and the rank is computed on read.
`model_pick_routes.py` serves it.

**Permissions** (`learning/perms.py`): `traces.view` and `learning.view` for team roles, `prompts.edit`
(owner, producer, director), `prompts.promote` and `evals.manage` (owner, director), `evals.run` (owner,
producer, director). Clients see none of it. Text, inputs and verdicts reach a reader only from projects they
can see; counts and averages are company-wide.

**Extension hooks** (lists and dicts other changes register into): `library_service.PROMOTE_CHECKS` and
`PROMOTE_EVIDENCE`, `evals.SCORE_HOOKS`, `model_picks.TEAM_RATING_HOOKS`, and `evalruns.VARIANT_QUOTE`,
`START_BY_PURPOSE` and `RUN_OUT_BY_MODE`. evals-and-arena uses them for promotion checks, judges, the arena
and variant runs.

## Evals and the arena

`apps/api/studio/evals/` and `apps/api/studio/arena/` (change evals-and-arena) build on the learning loop's
hooks. Paid work (online runs, variant runs, arena scenario runs, recording) always shows a quote first and
runs only after an explicit yes; tests use the mock provider and the fake adapter.

**Offline evals.** The library's shipped eval sets replay through the real prompt, generation, judge and
scoring code, with recorded model answers in place of calls (`offline.py`, `replay.py`):

```bash
cd apps/api && uv run python -m studio.evals offline                 # every shipped set; writes eval-report.json
cd apps/api && uv run python -m studio.evals offline --set redteam   # one set
cd apps/api && uv run python -m studio.evals offline --set <key> --record --provider <id>   # paid: quote, then yes
```

Each set is compared with its newest baseline (`eval_baselines`) for the live prompt version. A set fails
when its mean drops by more than the baseline's tolerance, when a critical case (`"critical": true`) that
passed now fails, when there is no baseline, or when a recording is missing. The message names the set, the
version and the record command. Record mode is the only path that calls real models; it writes recordings
under `library/recordings/` and a new baseline through the library tool. Paid baselines are recorded by a
maintainer, never in CI.

**Online evals and monitors.** `online.py` runs a variant eval (prompt versions or models side by side) from
an accepted quote. `textruns.py` runs text sets such as the red-team set. `monitors.py` samples live outputs
with a judge on a budget, and `drift.py` raises an alert when a monitored mean drops past its threshold.

**Judges and calibration.** A judge is (judge model, judge prompt version, rubric version). `judges.py` lists
them with their use counts and status. `labels.py` draws a blind sample, half passes and half fails, from
eval results and automatic checks for people to label. `calibration.py` computes Cohen's kappa with a
bootstrap interval, the false-pass rate with a Wilson interval, and the agreement between labellers. A judge
is calibrated at κ ≥ 0.6, false passes ≤ 10% and ≥ 30 labels (`PUT /eval-settings`). Promoting a version on an
uncalibrated judge needs `uncalibrated_ack`, which is stored in the evidence.

**The arena.** A pool comes from a finished eval run (one battle per case per pair of contenders) or a
two-take pair. Voters see blind copies (`blind.py` re-encodes images and strips video metadata into new
assets with opaque names), sides chosen per voter by an HMAC, and nothing that names a contender until
they vote. A vote is left, right, skip or both bad (with a review reason; it counts in that prompt's
rejection cluster). `rating.py` fits Bradley-Terry with bootstrap intervals. A win is significant when the
rating-difference interval excludes 0, with ≥ `arena_min_votes` direct votes (30) from ≥ min(`arena_min_voters`
(3), members who can vote) people. `feeds.py` turns a significant candidate-over-live win into promotion
evidence when there is no eval win (publish accepts it too), and folds the arena win probability into a
model's team rating once it has 20 decisive votes in that scenario.

**Permissions and scope.** `evals.run`, `evals.manage`, `evals.label`, `arena.vote` and `arena.manage`
(`evals/perms.py`). Every eval, label item, pool, battle, vote and reveal is limited to the projects the
caller can see (`visible_projects`); ratings and counts are company-wide aggregates.

## The prototype

`prototype/` holds the original stdlib-Python + Preact app (film folders on disk, `claude -p` in
threads, reading aloud with Qwen3-TTS on the dev box). It is kept for reference: its briefs
(`prototype/server/briefs.py`) hold the writing craft and will be ported, not rewritten. To run it:

```bash
cd prototype && python3 server/serve.py   # opens http://127.0.0.1:8790; needs the claude CLI
```

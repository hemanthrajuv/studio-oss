# Studio: scope and tech stack

Status: draft for review, 2026-12-03. Nothing below is built yet unless marked **(built)**.

## Scope

An AI film and content studio for creative studios. It runs as hosted multi-tenant SaaS and is also self-hostable as open source.

### 1. Organisations, teams and workflows
- A company (tenant) runs several organisations.
- Members get roles across pre-production and production.
- Admins set up:
  - workflows, with custom prompts at each step
  - which model handles each step
  - projects
- The current film pipeline (premise → script → critique → breakdown → cards → generation) ships as a **template workflow**. Admins can clone it, or build a workflow from scratch with an AI copilot.
- Workflows run in two modes:
  - **reviewed**: a human approves at each gate
  - **draft**: no human steps; an LLM judge scores each step and sends weak work back to revise, within caps on rounds and budget

### 2. Assets and quick tags
- Assets are global (company-wide) or tied to one project, and are found by tags.
- Quick tag pickers for camera, look, lens, lighting and similar. Each choice is a visual card, and picking one adds its prompt text.
- 3D renders: an LLM writes Blender scripts, and they run in a sandbox on the server.

### 3. Feedback on wasted generations
- Users flag a rejected generation and say why.
- Each flag links everything that produced the output: the prompt, the selected tags, the original and enhanced prompts, the model and settings, and earlier and later versions of the same shot.
- An LLM reviews the flags and suggests changes to workflows and prompts.

### 4. Video editing (proposed)
- We store our own timeline JSON and render it with ffmpeg.
- The in-browser editor would be Omniclip (MIT), pending a one-hour test.

### Out of scope for now
- Social posting, marketplaces, mobile apps.

## Tech stack

| Area | Choice | Why |
|---|---|---|
| API | Python, FastAPI, SQLAlchemy, Alembic | Same language as LangGraph and the AI tooling |
| Web | Next.js; TypeScript client generated from OpenAPI | Typed end to end |
| Agents / workflows | LangGraph; workflows stored as versioned JSON and compiled to graphs; Postgres checkpointer | Built-in pause for human gates; judge loop for draft mode |
| Database | Postgres (CloudNativePG); row-level security on tenant/org | Isolation enforced by the database, not just by app code |
| Storage adapters | SQL by URL (sqlite / postgres / mysql); object store local or S3-compatible (R2, MinIO, B2) **(built)** | Swap engines through configuration |
| Jobs | Postgres queue (`SKIP LOCKED`); worker pools: llm, gen, gpu, blender, render | No Redis or Kafka to run |
| Prompts | Versioned in our own database, with labels (prod / staging) | No extra service |
| Evals | promptfoo (MIT) and DeepEval (Apache-2.0) in CI; LLM judges in production | Light, permissively licensed |
| Metrics / logs / traces | OpenTelemetry → Prometheus, Loki, Tempo, Grafana | Standard and self-hosted |
| LLM tracing | OpenLIT SDK; Arize Phoenix (one container on Postgres) | Lighter than Langfuse, which needs ClickHouse, Redis and S3 |
| Errors | GlitchTip (MIT, accepts the Sentry SDK) | Lighter than self-hosted Sentry, and avoids its FSL licence |
| Session replay | rrweb (MIT), still open | No heavy replay service |
| Deploy | k3s; one Helm umbrella chart; Traefik, cert-manager, External Secrets / SOPS | Same chart self-hosted and in our cloud |
| Repo / CI | Monorepo (`apps/`, `packages/`); CI tests only changed packages; nightly integration run only on days with commits | Fast CI |
| Licence / business | AGPL-3.0 core plus commercial `ee/` folder (open); per-seat plan plus metered generation credits or bring-your-own keys; target ≥70% gross margin at 1,000 users | Open source that still pays for hosting |

## Open decisions
1. AGPL core with a commercial `ee/` folder?
2. Session replay: rrweb for user sessions, or only replay of AI runs?
3. Auth: a self-hosted identity server, or a managed provider for the hosted edition?
4. Recover or rewrite the missing stage-checklist files?
5. Run the Omniclip test?

The full decision record (ADR-001 to ADR-018) will be added separately.

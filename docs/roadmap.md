# Studio build roadmap

Each row is one OpenSpec change under `openspec/changes/<name>`, built and archived in this order.
Use-case IDs refer to `docs/product-overview.md`; plan IDs refer to `../studio-plan/plan.json`.

| # | Change | Delivers (use cases) | Plan items | Depends on |
|---|---|---|---|---|
| 1 | `foundations` | S1, S5, S8, O1 | FND-1..9 | — |
| 2 | `people-and-roles` | S2, S3, S4, M7 | ORG-1..5 | 1 |
| 3 | `projects-and-board` | S6, S7, M1–M6 | PM-1..8 | 2 |
| 4 | `development-stages` | D1–D9 | DEV-1..3 | 3 |
| 5 | `preproduction-and-references` | P1–P8, R1–R4, D10 | PRE-1..6, DEV-4 | 4 |
| 6 | `generation-core` | G1–G7, G9, G16 | GEN-1..5, 7..10 | 5 |
| 7 | `takes-and-edits` | G8, G10–G15 | GEN-6, 11..15 | 6 |
| 8 | `review-and-approval` | V1–V6 | REV-1..6 | 7 |
| 9 | `learning-loop` | L1–L7, O4 | LRN-1..7, OSS-4 | 8 |
| 10 | `evals-and-arena` | L4–L6 (extended), O5; proposed L8–L11 | — (owner request 2026-12-11) | 9 |
| 11 | `agent-security` | C2–C4, W3, W4, R1, R2, D4, S5 (safety side); proposed C7–C9 | — (owner request 2026-12-11) | 10, 5 |
| 12 | `copilot-and-mcp` | C1–C6 | COP-1..5, 7 | 11 |
| 13 | `workflows` | W1–W4 | COP-6 | 12 |
| 14 | `edit-and-delivery` | E1–E6 | EDT-1..6 | 8 |
| 15 | `open-source-release` | O2, O3, O5 | OSS-1..3, 5..8, FND-10 | all |

New changes (2026-12-11):
- `evals-and-arena`: CI eval harness on recorded fixtures, real-model and drift evals behind quotes, judge
  calibration against human labels, and a blind pairwise arena (Bradley-Terry with intervals) that feeds
  prompt promotion and model picks.
- `agent-security`: threat model, untrusted-content blocks, per-agent tool allowlists with propose-only
  writes, egress allowlist with SSRF guards, secret redaction, per-token limits, audit log, kill switch, and a
  merge-blocking red-team suite; copilot-and-mcp and workflows build on it.

Amended (2026-12-11): `learning-loop` keeps shipped prompts, rubrics and eval cases in
`library/library.sqlite` committed to git (with a SQL text twin for review); Postgres keeps only tenant state.

Later (not planned now): live-action schedule and call sheets (P9, PM-9).

## Defaults chosen by the orchestrator (2026-12-10)

These were open decisions in `product-overview.md` §11; each can be revisited.
1. Licence: AGPL-3.0 core, CC-BY-4.0 packs; no `ee/` folder yet.
2. Sign-in: self-hosted email + password; no third-party identity provider.
3. Session replay: AI-run replay only (traces), no user session recording.
4. Rebuild on the planned stack; the prototype is kept in `prototype/` as reference.
5. Browser editor: a simple built-in timeline first; HyperFrames embed is a later option.
6. Stage checklists: rewritten fresh as data in the development and pre-production changes.
7. Real-maker validation (5–8 makers) is a post-build activity, not a blocker.

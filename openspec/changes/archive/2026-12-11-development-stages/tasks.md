# Tasks

## 1. Document engine

- [x] 1.1 Migration 0004 part 1: `writing_settings`, `work_items`, `work_versions` (only `name` updatable by the app role), `item_approvals`, `version_notes`, `prompt_snapshots`; verify upgrade/downgrade and a test that updating a version's body as the app role fails
- [x] 1.2 `studio/writing/docs.py` ported from `films.Store`: add version with `based_on`, round counter for script items, revision colours, approve/unapprove with history, notes pinned and marked done, derived status (`working`, `empty`, `needs_a_look`, `approved`, `review`); verify unit tests ported from the prototype rules: colour of version 10 is white, rounds shared across drafts and critiques, stale when upstream re-approved, approved only when approved is latest
- [x] 1.3 Item-type registration (`premise_version`, `script_version`, `critique`, `story_fact`, `idea`), share visibility on reads, and `activity.record` on every mutation; verify tests: client reads a shared version and gets 404 on an unshared one; activity coverage test passes

## 2. Briefs, packs and estimates

- [x] 2.1 Port brief texts into `studio/writing/briefs/*.md` with id/version front matter, the renderer, `split_facts`/`split_changes`, and `prompt_snapshots` dedup; verify golden tests that rendered premise, draft, revise and critique prompts contain each ported section verbatim, and parser tests for missing and malformed tails
- [x] 2.2 Write `packs/story-rubric/` (pack.yaml, rubric.yaml with sources, pass mark 0.70) and `packs/story-craft/` (premise, script, critique notes, sources cited), the minimal pack reader, and Gate A/B checklists `checklists/premise.yaml`, `script.yaml` from `films.GATES`; verify pack structure tests and a start-up test that a missing pack file fails clearly
- [x] 2.3 `llm.estimate()` with the config price table and included-plan adapters, `GET /writing/estimate`, and the `max_cost_usd` rule (missing → 422 with estimate, exceeded → 409); verify tests with the fake adapter set to a paid price and to included

## 3. Premise and brainstorm

- [x] 3.1 `POST /writing/start` (idea or pasted script → script v1 `pasted` by the user), `PATCH /writing/brief`, `GET /writing`; verify tests for both entries, empty text refused, second start refused, brief present in the next rendered prompt
- [x] 3.2 `writing.premise` job and `POST /premise/run` (idea, script-drawn and revise variants; chosen logline block; open notes addressed and marked done; facts proposed; lineage written); verify tests with recorded fake replies: ten sections present, revision lineage names the previous version and notes, proposed facts linked to the version
- [x] 3.3 Hand edit route, approve with `pass_gate` for solo, gate requirement/snapshot/current-versions/next-steps registration for `premise`; verify tests: hand edit makes a new version by the user, approving meets Gate A's requirement, solo approve-and-pass passes Gate A only when the checklist is complete
- [x] 3.4 Ideas: `ideas`, `idea_votes`, `idea_events` tables (migration 0004 part 2), `writing.loglines` job, add/edit/vote/keep/cut/choose routes with history; verify tests: five generated ideas marked as model, editing keeps the model text in history, only one chosen per project, chosen logline appears in the next premise prompt

## 4. Script

- [x] 4.1 `writing.script_draft` and `writing.script_revise` jobs and routes guarded by Gate A, Fountain clean-up, changes list, notes and critique in the revise prompt; verify tests: draft before Gate A 409, draft lineage names the premise version, revise lineage names the critique and notes, Markdown-wrapped reply stored as plain Fountain
- [x] 4.2 Hand writing, `.fountain` import and export, version names, and `GET /versions/{a}/diff/{b}` (line diff); verify tests: round trip export→import is identical, renaming does not change the body, diff marks added and removed lines in order
- [x] 4.3 Script approval guarded by Gate A, `script` gate requirement (approved, not needs a look), Gate B snapshot `{script, premise}`, next steps; verify tests: re-approving the premise flags the script and Gate B as needs a look, a new draft clears the script flag

## 5. Critique

- [x] 5.1 Migration 0004 part 3: `critiques`, `critique_notes`; critique JSON schema from the ported shape plus `notes[]` and `rubric_scores[]`; `writing.critique` job taking the next round; `body_md` rendering with the prototype headings; verify tests with a recorded fixture: every heading rendered, second critique keeps the first, round number shared with drafts
- [x] 5.2 Quote anchoring (exact, then longest-sentence fallback; line mapping; unlocated kept), rubric scoring (weighted total, pass mark, rubric id@version), "Keep open" on gap rows creating a kept open fact; verify unit tests for anchoring edge cases (curly quotes, wrapped lines, paraphrase) and an API test for keep-open

## 6. Story facts

- [x] 6.1 Migration 0004 part 4: `story_facts` with the case-insensitive unique index, `fact_events`; fact routes (add, keep, skip, edit, change kind, history) and proposed-fact intake from versions and critiques; verify tests: invalid kind 422, duplicate text returns the existing fact, history records edits
- [x] 6.2 Facts block in every writing prompt grouped decided / true / open with the ported labels, kept facts only; verify golden test that an open fact appears under OPEN ON PURPOSE and a skipped fact does not appear

## 7. Read aloud

- [x] 7.1 Paragraph splitter for Markdown and Fountain documents; voice adapters `browser`, `http` (prototype contract) and `fake`; `GET /readaloud/config`; `users.read_speed` and `PATCH /me/settings`; verify unit tests for splitting a script and a critique, and an adapter contract test against a local stub server
- [x] 7.2 Migration 0004 part 5: `tts_cache`; `readaloud.voice` job (batches of four from the start paragraph, cache by voice+text, job events with URLs, cancel the user's previous reading, usage with GPU seconds and zero cost) and `POST/GET /readings`; verify tests with the fake adapter: second reading voices only the changed paragraph, starting another reading cancels the first, client gets 404 for an unshared document

## 8. Web

- [x] 8.1 Regenerate the API client; Start page and Brainstorm page (cards, model tint, vote, keep, cut, edit, choose, more loglines with estimate, history); verify Playwright with the fake adapter: start from an idea → generate loglines → choose one
- [x] 8.2 Premise page (document view, version rail, notes margin, revise with estimate, hand edit, Gate A panel, solo approve-and-pass); verify Playwright: solo maker writes a premise, ticks Gate A, approves and sees Gate A passed on the desk
- [x] 8.3 Script page (Fountain renderer with revision tint, rounds list, editor with save and name, import/export, compare view, Gate B panel); verify Playwright: draft → hand edit → compare the two versions and see the changed line
- [x] 8.4 Critique view (sections, margin notes linked to lines, not-located list, rubric panel, gaps with Keep open) and the Facts panel and page; verify Playwright: critique a draft → click a note → the line scrolls into view → keep a gap open → it shows under kept open facts
- [x] 8.5 Read-aloud bar (browser voice by default, server voice when configured, speed remembered, current paragraph highlighted and scrolled); verify Playwright with a stubbed `speechSynthesis`: start at scene 2, highlight moves, speed 1.3× persists after reload
- [x] 8.6 Document the brief files, the port map, the pack layout and the read-aloud voice settings in `docs/technical.md`; verify each documented file path exists

## Workflow follow-up

- Compare critiques and drafts against the prototype on one real project before archive.
- Archive the change after verification.

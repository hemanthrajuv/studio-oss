# Proposal

## Why

The writing stages are the part of the prototype that works and that makers trust: an idea or a pasted
script becomes a premise, the premise becomes a script, and the script is critiqued and revised in
numbered rounds until a cold viewer would understand it, with facts kept as canon and every document
readable aloud. None of it runs on the new stack, it has no roles or gates, and three planned pieces are
missing: a logline brainstorm, hand writing in Fountain with named versions and a diff, and critique notes
tied to lines and scored against a story rubric. This change ports the prototype's writing craft
(`prototype/server/briefs.py`) and its versioning, approval and "needs a look" rules
(`prototype/server/films.py`) into the premise and script stages built by projects-and-board.

## What Changes

- Start a film from a loose idea or a pasted script, with an optional standing brief; a pasted script
  becomes script version 1 "by you" and the premise is drawn out of it.
- Premise: drafted and revised by the model in the ported premise shape (one-sentence ache, send test,
  logline, irony engine, bookend, the clip, the people, shape, format and feel, choices I made), with
  notes pinned to versions and approval of a specific version at Gate A.
- Logline brainstorm: generate several loglines from the premise or idea, add your own, vote, keep or cut,
  and choose one, with history and model suggestions marked as such.
- Script: first draft from the approved premise, revisions from a critique and the maker's notes, in the
  house's append-only numbered rounds (draft, critique, draft...) with industry revision colours, and a
  short "what this version does" note per draft.
- Hand writing in Fountain: edit in the browser, import and export `.fountain`, name versions, and diff
  any two versions.
- Critique: the ported critique (what's working, what's emotionally false, Gate B ledgers, hook /
  coherence / payoff, gaps a cold viewer is left with, flat-script diagnostics, summary), produced as
  structured data so every note cites the exact line it is about and is scored against the story rubric.
- Story facts: every draft and critique proposes facts (decided / true / open on purpose); kept facts are
  canon in every later prompt; open-on-purpose questions are never answered.
- Read aloud: any premise, script or critique is read aloud paragraph by paragraph with the current line
  highlighted, at a speed the app remembers; a self-hosted voice server is used when configured, the
  browser's own voice otherwise, and voiced paragraphs are cached.
- Shared versioned-document engine (`work_items`, `work_versions`) with append-only versions, version
  lineage, approvals and "needs a look", available to later stages.
- Gate A and Gate B checklists (ported from the prototype gates) and gate requirements registered with
  projects-and-board; desk next steps for both stages.
- A writing estimate on every model button; the run starts only with a cost ceiling the user accepted.

Use cases delivered: D1, D2, D3, D4, D5, D6, D7, D8, D9 (plan items DEV-1, DEV-2, DEV-3).

Out of scope:
- Breakdown, pre-production cards and research (preproduction-and-references); D10 moodboard (same).
- The prompt library with live / candidate / retired prompts and evaluations (learning-loop): the briefs
  ship as versioned files here, and every output records which brief and which version made it.
- The content-pack loader and craft index (learning-loop: content-packs): this change reads its two
  starter packs (`story-craft`, `story-rubric`) with a minimal file reader in the same YAML/Markdown layout.
- Voice and music generation for films (takes-and-edits: music-and-voice); read-aloud is for listening to
  documents only.
- Real-time co-editing of one script by two people (last save wins, each save is its own version).

## Capabilities

### New Capabilities
- `premise`: starting from an idea or a script, the standing brief, drafting and revising the premise,
  the logline brainstorm, and approving a premise version for Gate A.
- `script`: model drafts and revisions in numbered rounds, hand writing in Fountain, import and export,
  named versions and diffs, approval for Gate B, and "needs a look" when the premise changes.
- `critique`: critiques of a script version with line-anchored notes, the gaps table, and a score against
  the story rubric.
- `story-facts`: proposing, keeping, editing and skipping facts, and keeping every later prompt inside
  the kept facts.
- `read-aloud`: listening to any document with the current line highlighted, a remembered speed and
  cached voicing.

### Modified Capabilities
(none)

## Impact

- API: `studio/writing/` (documents engine, briefs, premise, script, critique, facts, ideas) and
  `studio/readaloud/` (voice adapters, cache, reading jobs); job kinds `writing.*` (pool `llm`) and
  `readaloud.voice` (pool `gen`); model gateway gains a per-feature estimate.
- Database: migration 0004 (`writing_settings`, `work_items`, `work_versions`, `item_approvals`,
  `version_notes`, `critiques`, `critique_notes`, `story_facts`, `fact_events`, `ideas`, `idea_votes`,
  `idea_events`, `prompt_snapshots`, `tts_cache`; `users.read_speed`).
- Files: `apps/api/studio/writing/briefs/*.md` (ported prompt texts), `studio/projects/checklists/premise.yaml`
  and `script.yaml`, `packs/story-craft/`, `packs/story-rubric/` (written fresh, sources cited).
- Web: Start, Brainstorm, Premise, Script (reader, Fountain editor, diff, rounds), Critique, Facts panel,
  and a read-aloud player bar.
- Dependencies: none new on the API (difflib); a small Fountain renderer in the web app.

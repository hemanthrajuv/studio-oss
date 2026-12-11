# Studio: what it does and who it is for

Status: product overview, 2026-12-10. This is the reference for the OpenSpec planning that follows.
Sources: `README.md`, `docs/spec.md`, `docs/scope-and-stack.md`, `docs/feature-brainstorm.md`,
`craft/house-lessons.md` and the plan board (`../studio-plan/plan.json`).
**Built** marks what exists in the prototype today. Everything else is planned.

---

## 1. In one sentence

Studio is where one person or a production house plans a film, makes it with AI models, reviews it and
finishes it, with a copilot that learns from every rejected output.

## 2. The problem it solves

Making a film is many jobs at once: writing, structure, casting, locations, props, camera, light, music,
editing and sound. Making one with AI models adds more: which model does which job, how to prompt each
one, how to keep a face the same across 35 shots, and how not to waste money on re-rolls.

What goes wrong today, from our own films and from published maker surveys:

| Problem | What it costs |
|---|---|
| Makers jump between four or five tools (chat, image app, video app, editor, spreadsheet) | Context is lost at every handoff, and no one knows which prompt made which frame |
| Characters, outfits and places drift from shot to shot | Shots are thrown away and re-rendered |
| About 80% of our discarded generations were redo rounds | Most of the spend goes on wrong attempts, not on finished seconds |
| Lessons from a rejected take live in someone's head | The same mistake is paid for again on the next film |
| Teams re-learn the same craft and the same model quirks | Nothing becomes a shared standard |
| Paid generation runs without a clear price | Budgets are blown before anyone looks |

## 3. What Studio does about it

1. **One road from idea to finished film.** A fixed series of stages, each with a gate where a human
   looks and approves.
2. **Every output is traceable.** Each image or clip records the prompt, presets, references, model,
   seed, settings and the versions before and after it.
3. **Nothing paid runs without a quote and a yes.** Cheap drafts find the right prompt; the paid final
   is rendered only from the chosen draft.
4. **Rejections teach the system.** A rejected take is flagged with its reason; flags cluster into
   patterns; a better prompt is proposed and goes live only if it wins an evaluation.
5. **Experts set the standard once.** Workflows, model choices, prompts and quality bars are set by
   experienced people, and everyone else works inside them.

## 4. Who uses it

### Solo maker
One person who writes, directs, generates and edits, often on a home GPU or small credit packs.
Needs: start in one click, one record per shot, a price before each run, consistent characters and
places, and the ability to go back to an earlier take. Does **not** need roles, client rounds or
per-member spend, and should never see them.

### Production house (roughly 3 to 30 people)
Producer, director, writers, artists, editor, and clients who approve.
Needs: tasks with owners and dates, roles and approvals at each stage, client review by link with
rounds counted, spend per project and per person, strict isolation between clients, and a shared
prompt library that improves.

### Organisation admin / expert
Sets the house standard: workflows and their prompts, which model handles each step, quality rubrics,
and what counts as good enough at each gate.

### Client or guest reviewer
Sees only what is shared with them, comments without an account, and approves.

### Claude (through MCP) and the in-app copilot
Can run a project by conversation, using exactly the same API and permissions as the signed-in user.

### Self-hoster and open-source contributor
Runs Studio on their own machine or cluster, adds model vendors as plugins, and contributes presets and
rubrics as content packs.

## 5. The workflow

```
START ─► PREMISE ─► SCRIPT ─► BREAKDOWN ─► PRE-PRODUCTION ─► REFERENCES ─► GENERATION ─► REVIEW ─► EDIT ─► DELIVERY
idea or  Gate A     Gate B    Gate C       cards, one by one   Gate D       draft → final  approve   timeline  exports
script
```

Rules that hold at every stage (**built** for the writing stages):
- Each item is **Draft → Review → Approved**, and approval is of a specific version.
- A note creates a new version. Old versions are never overwritten. Hand edits are saved as versions "by you".
- Each version records what it was based on. If something upstream is re-approved, downstream items
  show **Needs a look**. Nothing is rewritten silently.
- Each gate has a checklist. Approving with open boxes needs an explicit "approve anyway".

---

## 6. Use cases, stage by stage

Each use case is written as *who* → *what they do* → *what they get*.

### 6.1 Getting started

| # | Use case | Persona | Status |
|---|---|---|---|
| S1 | Sign up and land in a workspace of one, with sensible defaults and no setup forms | Solo | Planned |
| S2 | Turn a solo workspace into a team later without losing work | Solo → House | Planned |
| S3 | Invite people by link or email and give each a role (owner, producer, director, artist, editor, reviewer, client) | House | Planned |
| S4 | Trust that a role's limits hold even if someone calls the API directly | House | Planned |
| S5 | Know that one client's project can never be read by another team | House | Planned |
| S6 | Start a project from a template: short film, ad, music video or episode, each with its own stages | Both | Planned |
| S7 | Rename or remove stages in a project's template | Both | Planned |
| S8 | Run Studio locally with one command and sample data | Self-hoster | Planned (prototype runs with one `python3` command) |

### 6.2 Development: idea, premise and script

| # | Use case | Persona | Status |
|---|---|---|---|
| D1 | Start from a loose idea **or** paste a finished script (the premise is then drawn out of it) | Both | **Built** |
| D2 | Turn the idea into a clear premise (one-sentence ache, send test, irony engine, the clip) and approve it at Gate A | Both | **Built** |
| D3 | Brainstorm several loglines from a premise and keep the one you like, with history | Writer | Planned |
| D4 | Get a script drafted, critiqued and revised in numbered, append-only rounds until a cold viewer would understand it (Gate B) | Writer | **Built** |
| D5 | Read a critique's **Gaps** table: every question a cold viewer is left with, marked open on purpose or filled with the smallest on-screen fix | Writer, director | **Built** |
| D6 | Write by hand in screenplay format (Fountain), with named versions and a diff | Writer | Planned |
| D7 | Get notes tied to specific lines, scored against a story rubric | Writer | Planned |
| D8 | Keep facts as canon (decided / true / open on purpose) so later writing never contradicts them | Both | **Built** |
| D9 | Have any document read aloud, with the current line highlighted and a remembered speed | Both | **Built** |
| D10 | Collect a moodboard and attach its images to shots as references | Director | Planned |

### 6.3 Pre-production: breakdown, cast, places, shots

| # | Use case | Persona | Status |
|---|---|---|---|
| P1 | Break the script into acts, scenes and beats; each beat has Shown / Said / Music / Conveys / Moves forward / Iconic frame / seconds, with counted budgets (Gate C) | Both | **Built** |
| P2 | Get characters, locations, props, scene plans and a music brief drafted as cards, one at a time in a suggested order, and approve each | Both | **Built** |
| P3 | Correct what the breakdown pulled out of the script, with manual edits surviving a re-run | Producer | Planned |
| P4 | Keep characters, places and props in an asset library, company-wide or per project, found by tags; each state (wet, night) is its own asset | Both | Planned |
| P5 | Lock a character as a written descriptor plus a reference plate, with versions; a lock must pass a set of test images | Director | Planned |
| P6 | Plan each shot: size, angle, move, length, one action, and whether you will cut inside it; a complexity score suggests a model | Director | Planned |
| P7 | See the film as storyboard cards with a keyframe slot per shot, reorder by drag | Director | Planned |
| P8 | Drop in a song and get bars, downbeats and vocal regions to cut on; shot times snap to the grid | Music-video maker | Planned |
| P9 | Group shots by location and day/night and export a call sheet (live-action, later, as a plugin) | Line producer | Later |

### 6.4 References (Gate D)

| # | Use case | Persona | Status |
|---|---|---|---|
| R1 | Approving a character, location or prop card starts web research that proposes 6–8 pictures and up to 5 facts | Both | **Built** |
| R2 | Keep or skip each finding; add your own by paste, drop or link; "Research again" with a steer | Both | **Built** |
| R3 | Kept pictures are read when the card is written and become image references for generation | Both | **Built** (generation side planned) |
| R4 | Generation waits until no findings are left to review and every character, place and prop has a kept picture | Both | **Built** as a gate |

### 6.5 Generation

| # | Use case | Persona | Status |
|---|---|---|---|
| G1 | Pick which model draws keyframes, makes video, music and voice, for the company or one project (project overrides company) | Both | Partly built (tiers configurable, not connected) |
| G2 | Be warned before using a model whose licence does not fit the job (e.g. research-only models on client work) | Producer | Planned |
| G3 | See the price before a run; nothing paid starts without a yes; caps per project; local runs show GPU time | Both | Planned |
| G4 | Get cheap draft images to find the right prompt, then render the final only from the chosen draft | Both | Planned |
| G5 | Generate start frames for a shot and see exactly what made each one (prompt, presets, references, model, seed, settings, earlier/later versions) | Director | Planned |
| G6 | Attach characters and places to a shot and say what each reference carries; duplicates that teach the same thing are flagged | Director | Planned |
| G7 | Click lens, move and light chips, and the right prompt text is added from the installed preset packs, with its source shown | Director | Planned |
| G8 | Animate an approved keyframe as two takes and keep the better seconds | Director | Planned |
| G9 | Run image, video and audio models on your own GPU (local ComfyUI) | Solo with GPU | Planned |
| G10 | Connect a hosted vendor with your own key and pay them directly | Team without GPU | Planned |
| G11 | Select several images and give one instruction (logo on the jacket, outfit B); one traced job per image, before and after kept | Artist | Planned |
| G12 | Try retrim, punch-in, flip or an insert before paying for a new take (flip blocked where it breaks continuity) | Editor | Planned |
| G13 | Fix one region or one second of a clip without a new take, where the model supports it | Editor | Planned |
| G14 | Generate score and voice inside the project; outputs land on the timeline | Both | Planned |
| G15 | Render a 3D blocking scene: an LLM writes a Blender script that runs in a server sandbox | Director | Planned |
| G16 | See what is running, queued or failed, with the real error, and retry or cancel | Both | Planned |

### 6.6 Review and approval

| # | Use case | Persona | Status |
|---|---|---|---|
| V1 | Reject a take and say why in two clicks (fixed reasons plus a note); the rejection becomes a flag linked to everything that made the take | Director | Planned |
| V2 | Keyframes cannot be animated until the named approver signs them off; blocked actions explain why | House | Planned |
| V3 | Compare two takes or versions side by side or as a wipe, with synced playback | Director | Planned |
| V4 | Pin a comment to an exact frame and draw on it; comments can become tasks | Reviewer | Planned |
| V5 | Send a client a link; they comment without an account; rounds are counted per deliverable; the link expires and can be revoked | Producer, client | Planned |
| V6 | Obvious failures are caught by an automatic check (frame grid plus a rubric judge) before a human looks | Both | Planned |

### 6.7 Learning loop

| # | Use case | Persona | Status |
|---|---|---|---|
| L1 | Open any run and see each step, its cost and its time | Both | Planned |
| L2 | Keep prompts by model and scenario, one live version each (live / candidate / retired); every take records the version used | Team | Planned |
| L3 | See that many rejections share one cause, with example takes | Lead | Planned |
| L4 | Score a prompt against a rubric on a fixed test set | Lead | Planned |
| L5 | A suggested prompt goes live only if it beats the live prompt in an evaluation | Lead | Planned |
| L6 | See which model the team rates best for a kind of shot, starting from public benchmarks | Both | Planned |
| L7 | Add presets and rubrics as plain files with a test (content packs) | Contributor | Planned |
| L8 | Block a merge when a prompt or rubric change makes offline evals worse | Contributor | Planned |
| L9 | Watch live models for drift on a small monthly budget | Owner | Planned |
| L10 | Check an AI judge against human labels before trusting its scores | Producer | Planned |
| L11 | Compare two outputs blind in an arena and turn the votes into ratings | Producer, artist | Planned |

### 6.8 Copilot and Claude (MCP)

| # | Use case | Persona | Status |
|---|---|---|---|
| C1 | Ask "what is next?" on any page and get an answer about this project | Both | Planned |
| C2 | Ask the copilot to do a step and confirm before it runs; anything that spends needs a quote | Both | Planned |
| C3 | The copilot can never do more than the signed-in user; every action is traced | Owner | Planned |
| C4 | Connect Claude to Studio with one snippet and run a project by talking to it (project, script, shots, generate, review, export) | Both | Planned |
| C5 | Create and revoke scoped tokens, with a connection test | Both | Planned |
| C6 | See why a suggestion was made: the answer names the craft-pack entry it used | Learner | Planned |
| C7 | Pause every agent in a workspace with one switch | Owner | Planned |
| C8 | See an audit log of everything an agent did and why it was allowed | Owner | Planned |
| C9 | Cap a token's calls and spend per minute and per day | Owner | Planned |

### 6.9 Workflows (admin)

| # | Use case | Persona | Status |
|---|---|---|---|
| W1 | Clone the film pipeline template and change the prompt and model at each step | Admin | Planned |
| W2 | Build a workflow from scratch with an AI copilot | Admin | Planned |
| W3 | Run a workflow in **reviewed** mode (a human approves each gate) | Admin | Planned |
| W4 | Run a workflow in **draft** mode (an LLM judge scores each step and sends weak work back, capped by rounds and budget) | Admin | Planned |

### 6.10 Project management

| # | Use case | Persona | Status |
|---|---|---|---|
| M1 | Open a film and see where it stands, what is next and what is blocked | Both | Planned |
| M2 | See every piece of work on a board by stage and drag it along | Producer | Planned |
| M3 | Assign a task to a person with a date, tied to a shot or scene; the assignee is notified | Producer | Planned |
| M4 | See everything waiting on me across all films, sorted by date (a plain to-do list for a solo maker) | Both | Planned |
| M5 | See who changed what and when | Producer | Planned |
| M6 | See credits and GPU hours against the budget, with a warning at 80% | Producer | Planned |
| M7 | See spend by person, project and model, and export it as CSV | Owner | Planned |

### 6.11 Edit and delivery

| # | Use case | Persona | Status |
|---|---|---|---|
| E1 | Approved takes drop onto a timeline in shot order, on the beat if there is music | Editor | Planned |
| E2 | Trim and reorder in the browser without leaving Studio | Editor | Planned |
| E3 | Music and voice sit at the right loudness per platform, with fades and ducking | Editor | Planned |
| E4 | Render the timeline to a file | Editor | Planned |
| E5 | Upscale chosen shots on your own GPU (grade first, original kept) | Editor | Planned |
| E6 | Export the versions each platform needs, tick a delivery checklist, and export OTIO for other editors | Producer | Planned |

### 6.12 Self-hosting and open source

| # | Use case | Persona | Status |
|---|---|---|---|
| O1 | Point Studio at local disk or any S3-compatible store, and SQLite, Postgres or MySQL, by config only | Self-hoster | **Built** (adapters) |
| O2 | Run on one machine with Compose or on a cluster with Helm, from the docs alone | Self-hoster | Planned |
| O3 | Add a model vendor by writing `estimate()`, `generate()` and `status()` | Plugin author | Planned |
| O4 | Get useful presets and rubrics on day one from starter packs, each entry citing its source | New user | Planned |
| O5 | See published evidence that the same model scores higher through Studio than with a plain prompt | Visitor | Planned |

---

## 7. Three end-to-end stories

**A solo maker's music video.** Maya drops in a song and a one-paragraph idea. Studio draws out a
premise, writes a treatment, breaks it into 35 shots snapped to the song's bars, and drafts the cast and
places. Web research proposes reference photos; he keeps a few. He locks the lead's face against a set of
test images. For each shot he clicks lens and light chips, generates cheap local drafts until the frame is
right, approves the quote, and renders the final. He rejects one take for "looking into the lens"; the
salvage menu offers a punch-in that saves it for free. Approved takes fall onto the timeline on the beat,
he trims, mixes to platform loudness and exports.

**A production house's ad.** The producer starts an "Ad" project from the house template that the creative
director set up months ago. The writer drafts; the director approves the script at Gate B. Artists are
assigned shots with due dates and see them under "My tasks". Keyframes cannot be animated until the
director signs them off. The client gets a review link, leaves frame comments, and round 2 is counted. The
producer watches spend against budget and gets a warning at 80%.

**Claude makes a film.** A user connects Claude to Studio through MCP with a scoped token and says "make a
two-minute film from this idea". Claude walks the same stages with the same API and permissions as the
user; every paid step stops for a quote and a yes, and every action is traced.

## 8. Principles that every feature must keep

1. A solo maker never sees a team feature they do not need.
2. The copilot has no hidden powers: it uses the same API as the buttons.
3. Nothing paid runs without a quote and a yes.
4. Every output can be traced to what made it.
5. Nothing is rewritten behind the user's back; old versions are kept.
6. Prompts, presets and rubrics are open, forkable files.

## 9. Out of scope for now

Social posting and ad publishing; marketplaces; mobile apps; live-action scheduling and call sheets (a
later plugin); training our own models; the full private craft database (the open repo ships a lighter
starter pack).

## 10. How we will know it works

- Re-rolls per approved shot go down.
- Cost per finished second goes down.
- The same rejection reason repeats less often.
- On public benchmarks and blind A/B tests, the same model scores higher through Studio than with a
  plain prompt.
- 5 to 8 real makers finish a short with it and rate it on a usability questionnaire.

## 11. Open decisions to settle before planning

1. Licence: AGPL-3.0 core with a commercial `ee/` folder?
2. Sign-in: self-hosted identity server, or a managed provider for the hosted edition?
3. Session replay: rrweb for user sessions, or only replay of AI runs?
4. Rebuild vs evolve: the prototype is stdlib Python plus Preact; the planned stack is FastAPI, Postgres,
   Next.js and LangGraph. Do we rewrite, or grow the prototype?
5. Browser editor: run the one-hour Omniclip test, or go with HyperFrames as the plan board says?
6. The stage-checklist files (`FILM_HARNESS.md`) are missing: recover or rewrite?
7. Scope evidence is thin on real per-shot tracking, client round counts and weekly routines; check with
   5 to 8 real makers.

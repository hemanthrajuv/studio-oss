# The shipped library

`library.sqlite` is the craft Studio ships with: prompts and every version of them, rubrics and their
versions, eval sets with their cases and baselines, and calibrated judges. `library.sql` is the same rows as
text, in a fixed order, so a change reads as a diff in review. Both are committed; neither holds anything
about a company, a person or a project.

The app opens `library.sqlite` read-only (an SQLite URI with `mode=ro&immutable=1`) and never writes it.
Postgres holds each company's own state: which version is live for them, their own versions, their eval runs.
Text in the library reaches model prompts later, so it is treated as untrusted there, like pack text.

## What it holds

| Table | Rows |
|---|---|
| `meta` | the file's `schema_version` |
| `prompts` | one per prompt key (`keyframe.still`, `take.image-to-video`, ...): title, scenario, model families |
| `prompt_versions` | every version of every prompt: number, text, variables, status (`live`, `candidate`, `retired`), source (`person`, `pack`, `company`), why, evidence |
| `rubrics`, `rubric_versions` | the rubrics automatic checks and evals score against, and every version of them |
| `eval_sets`, `eval_cases` | the shipped test sets and their numbered cases |
| `eval_baselines` | the score a prompt version got on a set, with the rubric and judge it was scored by |
| `judges` | a judge model and prompt for a rubric version, with its calibration |

A prompt or rubric has exactly one `live` version: the default a new company starts on.

## One-time setup: readable diffs

```
make setup
```

This sets `git config diff.sqlite3.textconv scripts/sqlite-textconv`. `.gitattributes` marks
`library/*.sqlite` with `diff=sqlite3 merge=binary`, so `git diff` and `git log -p` show the file as SQL (read
read-only through `sqlite3 -readonly`, or Python's `sqlite3` when the command is missing), and git never
tries to text-merge the binary file.

## Commands

Run from `apps/api`. Each command that writes rewrites both files; nothing else writes them.

```
uv run python -m studio.library build             # rebuild library.sqlite from library.sql
uv run python -m studio.library dump              # rewrite library.sql from library.sqlite
uv run python -m studio.library check             # the guard below; exit 1 on any problem
uv run python -m studio.library check --base origin/main   # also the append-only rule against a ref
uv run python -m studio.library import-packs      # new versions for changed pack prompts and rubrics
uv run python -m studio.library import-defaults   # v1 for new code-registered prompt keys
uv run python -m studio.library publish keyframe.still 1.1 --company "<workspace>" [--live]
```

`--dir <folder>` (before the command) points any of them at another copy of the two files.

- **import-packs** reads `packs/`. A prompt or rubric whose text differs from its key's newest version
  becomes the next version, `source=pack`. A key new to the library starts live; otherwise the new version
  is a candidate and the live one stays live. Running it again adds nothing.
- **import-defaults** adds v1 for each prompt key registered in code with `@prompts.default` that the
  library lacks.
- **publish** reads a company's version from your own Studio database (`--database-url`, else
  `DATABASE_URL`, else `STUDIO_DATABASE_URL`). It refuses unless that version won an eval run on the
  company's live rubric version. It appends it as the next library version with `source=company`, its why
  and an evidence summary (means, passes, cases, rubric version, the version it beat). No company name, user
  or case input is written. `--live` makes it the default for new companies; existing companies see it as
  a candidate.

## Offline evals

The eval sets here, their recordings (`recordings/`) and baselines are replayed by the offline harness. It
calls no model and needs no database:

```
uv run python -m studio.evals offline             # every shipped set against its baseline; exit 1 on a failure
```

A set fails when its mean drops by more than its baseline's tolerance, when a passing critical case now
fails, or when a recording or baseline is missing; the message names the record command. Recording
(`--set <key> --record --provider <id>`) calls real models, so it prints a quote and waits for a yes.
Commit the new recordings and baseline with the change that needed them.

Today the library ships two sets. `redteam` has no prompt and is checked by the agent's red-team tests
instead. `object-scene` (12 cases for `image.object-scene`, scored on `object-scene-basics`; written by
`python -m bench.object_scene add` from the repository root) has a **placeholder** baseline: mock pictures and
the fake judge (judge model `fake`), so replay is wired and green but its scores say nothing yet. Re-record it
on a real model and judge, within an approved quote, before trusting it. Recordings live in
`library/recordings/`, which the root `.gitignore` also matches (`recordings/`): add them with `git add -f`. The image starter sets and their first baselines wait on an approved recording quote
(evals-and-arena task 2.4).

## The review rule: append-only

Library rows are never edited or deleted, only added. A new version is a new row; a retired one changes
only its `status`. `check --base <ref>` fails on any row that existed at `<ref>` and was deleted or changed
in anything but its mutable column (`status`; `value` in `meta`; a judge's `calibration`).

`check` also fails when `library.sql` is not in canonical form, when the two files disagree, when the
SQLite file is dirty (extra tables or indexes, free pages, a `-wal`/`-journal`/`-shm` file beside it), when a
key has two live versions, when a pack's prompt or rubric matches no library version, and when a prompt key
registered in code has no library row. Each problem names the table and the row.

Review a library change like code: read the SQL diff, check each new version's source and evidence, and
make sure the change was written by one of the commands above.

## Resolving a merge conflict

The `.sqlite` file never merges; `library.sql` does, as text.

1. Resolve the conflict in `library/library.sql`. Both sides are append-only, so keep both sides' new
   rows. If both added a version with the same number for one key, renumber yours to the next free number.
2. Rebuild the binary from the text, then check:

   ```
   uv run python -m studio.library build
   uv run python -m studio.library dump
   uv run python -m studio.library check
   ```

3. `git add library/library.sql library/library.sqlite` and finish the merge.

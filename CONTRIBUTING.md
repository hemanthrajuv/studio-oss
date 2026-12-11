<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
# Contributing to Studio

Thank you for helping. This guide says where a change belongs, how to test it, and the few rules every
pull request must pass. Security problems are the exception: report them privately as described in
[SECURITY.md](SECURITY.md), never in a public issue or pull request.

## Where does my change belong?

| You want to... | It belongs in | Licence of your contribution |
|---|---|---|
| fix a bug or add a feature to the app (API, web, workers, jobs, permissions) | **core**: `apps/api`, `apps/web`, `deploy/`, `docs/` | AGPL-3.0-or-later |
| connect a new image, video or audio model vendor | a **provider plugin**: your own package built from `plugins/template-provider/` against `packages/studio-plugin-sdk/` (guide: [docs/plugins/provider-guide.md](docs/plugins/provider-guide.md)) | yours to choose (the template is MIT-0, the SDK MIT) |
| connect an editor, Blender add-on or other tool | a **tool plugin**: there is no tool-plugin SDK yet; open an issue describing the tool and the API calls it needs, and build it as a separate program against Studio's public API (`/api/docs`) and MCP server (`docs/mcp.md`) | yours to choose |
| share craft: preset chips, rubrics, prompt templates, scenarios, notes | a **content pack** under `packs/`, started from `packs/_template/` (format: [packs/README.md](packs/README.md)) | CC-BY-4.0 |

Rules of thumb:

- A model vendor never goes into core. Core ships only the mock provider and local ComfyUI; everything a
  self-hoster pays for is a plugin they choose to install.
- A pack holds craft, not code. Write every entry in your own words and cite a public source for it. Do not
  paste text from courses, books or paid material: the private-material scan compares pack text against
  fingerprints of material that must not be published and fails the build on a match.
- Nothing paid runs without a quote and an explicit yes, and every output records what made it. A change
  that weakens either is not accepted.

## Getting set up

Requirements: Python 3.12 with [uv](https://docs.astral.sh/uv/), Node 24 with pnpm, Postgres 17 (or Docker),
and ffmpeg. [docs/technical.md](docs/technical.md) explains the layout, every setting and how to run the app
for development (`make dev-api`, `make dev-web`, `make worker`).

## Tests

```bash
make test                                  # API tests (pytest) and the agent red-team cases
cd apps/api && uv run pytest tests/test_x.py   # one file
cd apps/web && pnpm exec playwright test   # web flows (needs the API and web dev servers)
cd apps/api && uv run python -m studio.packs test ../../packs/<name>   # one content pack
```

- Every change that adds behaviour adds its tests: pytest for the API, Playwright for key web flows.
- Tests never call a real model: `STUDIO_ENV=test` forces the fake adapter. Use a test database
  (`STUDIO_TEST_DATABASE_URL`); the suite downgrades its schema, so never point it at real data.
- A provider plugin runs the SDK's conformance kit (a `ContractTests` class in its tests, see the provider guide), with the network blocked.

## Checks every pull request must pass

All of them are scripts you can run before pushing:

| Check | Command | What fails it |
|---|---|---|
| Licence headers | `python3 scripts/check_headers.py` (`--fix` adds missing ones) | a source file without an SPDX header, or the wrong licence for its folder |
| Sign-off (DCO) | `python3 scripts/check_dco.py origin/main HEAD` | a commit without `Signed-off-by:` matching its author |
| Private material | `python3 scripts/check_private.py` | VPN addresses or host names, private words, personal emails, home folders, text from the private craft database, media without a licence entry |
| Secrets | `gitleaks dir . --config .gitleaks.toml` | API keys, tokens, private keys |
| Third-party licences | `cd apps/api && uv run python ../../scripts/notices.py --check` | a dependency whose licence is not on the allowed list, or a stale `THIRD_PARTY_NOTICES.md` |

### Licence headers

Every source file starts with one line naming its licence, after any `#!` line:

```python
# SPDX-License-Identifier: AGPL-3.0-or-later
```

```ts
// SPDX-License-Identifier: AGPL-3.0-or-later
```

The folder decides the licence: `packs/` is `CC-BY-4.0` (Markdown entries put the line inside their YAML
front matter), `packages/studio-plugin-sdk/` is `MIT`, `plugins/template-provider/` is `MIT-0`, and
everything else is `AGPL-3.0-or-later`. Files that cannot hold a comment (JSON, lock files, media) are
covered by `REUSE.toml`.

### Signing off your commits

Studio uses the [Developer Certificate of Origin](https://developercertificate.org/) instead of a CLA. By
signing off you state that you wrote the change or have the right to submit it under the project's
licence. Sign every commit with `git commit -s`, which adds:

```
Signed-off-by: Your Name <you@example.org>
```

The name and email must match the commit's author. To sign commits you already made:
`git rebase --signoff origin/main`, then force-push your branch.

In the private repository, commits up to the one named in `.github/history-baseline` predate the
sign-off rule and are exempt from the DCO and gitleaks history checks; every later commit is checked. The
public repository does not contain that commit, so nothing is exempt there.

### Dependencies

A new dependency must use a licence on the allowed list in `scripts/notices.py` (permissive licences, MPL,
LGPL for libraries, GPL only for separate programs such as ffmpeg). Regenerate the notices with
`cd apps/api && uv run python ../../scripts/notices.py` and commit `THIRD_PARTY_NOTICES.md`.

### Media

Commit only media you made or that carries a clear licence, and list each file in `media-licences.yaml`
with its licence and source. No film stills or frames from other people's work.

## Pull requests

- Keep a pull request to one change; describe what it does and how you tested it.
- Larger changes start as an OpenSpec proposal under `openspec/changes/` (see `openspec/config.yaml` for
  the decisions every change keeps).
- Database changes are Alembic migrations with a working downgrade, and a section in `UPGRADING.md` when
  self-hosters must do anything.
- New settings go into `.env.example`, `deploy/.env.example` and `docs/self-hosting/settings.md`; required
  ones also into `apps/api/studio/upgrade.yaml` so `studio doctor` can report them.

## Code of conduct

Be kind, assume good faith, and keep criticism about the work. Maintainers may remove comments or block
people who do not.

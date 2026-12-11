<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
# Security policy

## Reporting a vulnerability

Please report security problems privately. Do not open a public issue, pull request or discussion for them.

**How to report:** use GitHub's private vulnerability reporting on this repository: open the
**Security** tab, choose **Report a vulnerability**, and fill in the form. Only the maintainers see the
report. If you cannot use GitHub, say so in a public issue *without any details* and a maintainer will
give you another private channel.

Please include:

- what an attacker can do, and which part of Studio is affected (API route, web page, worker, job kind,
  provider plugin, deployment file);
- the version or commit, and how Studio was installed (Compose, Helm, development setup);
- steps to reproduce, or a proof of concept against your own install;
- whether you want to be credited, and under what name.

What Studio already checks, and the test behind each check, is listed in
[docs/security/review-2026.md](docs/security/review-2026.md).

Test only against installs you own. Do not access other people's data, run denial-of-service tests, or
use social engineering.

## What happens next

| Step | Target time |
|---|---|
| We acknowledge your report | within 3 working days |
| We confirm or reject it, with our assessment of severity | within 10 working days |
| A fix is released for a critical or high-severity issue | within 30 days of confirmation |
| A fix is released for a medium or low-severity issue | in the next regular release, at most 90 days |

We keep you informed at each step, agree a disclosure date with you, and publish a GitHub security
advisory with the fix (crediting you if you wish). If we cannot meet a target, we tell you why and when
to expect it.

## Supported versions

Security fixes go into the latest release. Self-hosters should upgrade to it; `UPGRADING.md` lists what
each release needs, and `python -m studio.doctor --env .env` reports what an install must change first.

## Scope

In scope: the code in this repository (API, web app, workers, Blender sandbox image, deployment files,
plugin SDK and template) and the default configuration they ship with.

Out of scope: third-party provider plugins and the model vendors they call (report to their authors),
vulnerabilities that need an already compromised host or administrator account, and findings from
automated scanners without a demonstrated impact.

## Hardening for operators

See [docs/self-hosting/](docs/self-hosting/) for the production setup: secrets in an environment file or
Kubernetes secret, HTTPS through the bundled proxy or your ingress, backups, the sandbox's limits, and the
optional host hardening (AppArmor, user namespaces) that the Blender sandbox does not require.

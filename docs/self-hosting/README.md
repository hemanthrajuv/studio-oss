<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
# Self-hosting Studio

Studio runs anywhere Docker runs. Pick one:

- **[One machine with Docker Compose](compose.md):** the simplest install, with optional HTTPS.
- **[Kubernetes with Helm](helm.md):** several replicas, per-pool workers, a bundled database option.

Then:

- [Settings](settings.md): every setting, and which ones are required.
- [Upgrades](upgrades.md): the doctor command, migrations, and what to do if one fails.
- [Backups](backups.md): back up and restore the database and media together.
- [Observability](observability.md): traces, metrics, logs and error reports (all off by default).
- [Hardening](hardening.md): optional host changes for stronger isolation. None are required.

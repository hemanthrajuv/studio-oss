<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
# Install on one machine (Docker Compose)

You need a Linux machine with Docker Engine 24 or newer and the Compose plugin, 4 CPUs, 8 GB of memory and
20 GB of disk (more for media). Nothing else on the host changes: no kernel settings, no AppArmor profiles,
no privileged containers.

The stack: Postgres, a one-shot `migrate` service, the API, one background worker per pool (`llm`, `gen`,
`render`), a sandbox for Blender renders (no network), the web app, and optionally Caddy for HTTPS.

## 1. Get the files

```sh
git clone <the Studio repository URL> studio
cd studio
```

## 2. Get the images

Use the published images (skip this step), or build them from your checkout:

```sh
deploy/scripts/build-images.sh
```

It prints the two values to put in your settings file in the next step.

## 3. Write your settings

```sh
cp deploy/prod.env.example deploy/.env.prod
chmod 600 deploy/.env.prod
for k in POSTGRES_PASSWORD STUDIO_APP_DB_PASSWORD STUDIO_SECRET_KEY; do
  sed -i "s/^$k=.*/$k=$(openssl rand -hex 32)/" deploy/.env.prod
done
```

Open `deploy/.env.prod` and check `STUDIO_PUBLIC_URL`: the address people will type in the browser. If
you built the images, set `STUDIO_IMAGE_PREFIX` and `STUDIO_VERSION` to what `build-images.sh` printed (and
remove the `#` before `STUDIO_IMAGE_PREFIX`). Every setting is explained in [settings.md](settings.md).

Keep `STUDIO_SECRET_KEY` safe: you need the same value to restore a backup.

## 4. Start

```sh
docker compose -f deploy/compose.prod.yaml --env-file deploy/.env.prod up -d --wait
```

The first start applies the database migrations, then starts everything else. When the command returns,
open `STUDIO_PUBLIC_URL` (by default <http://localhost:3480>) and sign up. The first account owns its
workspace; invite the rest of your team from Settings.

To check it from the command line:

```sh
curl -s http://127.0.0.1:3480/api/ready
# {"status":"ready","checks":{"database":"ok","objects":"ok","schema":"ok"}}
```

## HTTPS with the bundled Caddy

Point a DNS name at the machine, open ports 80 and 443, then in `deploy/.env.prod` set
`STUDIO_DOMAIN=studio.example.org` and `STUDIO_PUBLIC_URL=https://studio.example.org`, and start with the
`caddy` profile:

```sh
docker compose -f deploy/compose.prod.yaml --env-file deploy/.env.prod --profile caddy up -d --wait
```

Caddy gets and renews the certificate itself. Behind your own proxy instead, forward to the web port
(`STUDIO_WEB_PORT`, bound to `127.0.0.1` by default; set `STUDIO_WEB_BIND=0.0.0.0` only if the proxy runs on
another machine).

## Everyday commands

```sh
C="docker compose -f deploy/compose.prod.yaml --env-file deploy/.env.prod"
$C ps                    # what is running, and health
$C logs -f api           # API logs (JSON, one line per event)
$C logs -f worker-render # a worker's logs
$C down                  # stop (data stays in the volumes)
```

Upgrades: [upgrades.md](upgrades.md). Backups: [backups.md](backups.md).

## Without a language-model key

The copilot and writing tools need `ANTHROPIC_API_KEY`. To try Studio without one, set
`STUDIO_LLM_ADAPTER=fake`: the tools answer with placeholder text.

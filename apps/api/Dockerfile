# SPDX-License-Identifier: AGPL-3.0-or-later
# Studio API and worker image. Build context: the repo root (the API reads content packs from packs/).
#   docker build -f apps/api/Dockerfile -t studio-api .
# The code sits at /srv/apps/api so studio.config finds the repo root (/srv) the same way it does
# in a checkout; there is no .env inside the image, every setting comes from the environment.
FROM python:3.12-slim AS base

COPY --from=ghcr.io/astral-sh/uv:0.7.2 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_NO_CACHE=1 \
    PYTHONUNBUFFERED=1 \
    PATH=/srv/apps/api/.venv/bin:$PATH

WORKDIR /srv/apps/api

# ffmpeg 7 (Debian's build, run as a separate program) for takes, proxies, timeline and delivery renders.
# `upgrade` pulls the base image's security fixes (libc, openssl, zlib, zstd) that the tag may not have yet.
RUN apt-get update \
    && apt-get upgrade -y \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/* \
    && ffmpeg -version | head -1

# dependencies first (cached unless the lock changes); s3 extra so the S3 backend works by config alone
# the plugin SDK is a path dependency (../../packages/studio-plugin-sdk); it holds the provider contract
COPY packages/studio-plugin-sdk /srv/packages/studio-plugin-sdk
COPY apps/api/pyproject.toml apps/api/uv.lock ./
RUN uv sync --frozen --no-dev --extra s3 --no-install-project

COPY apps/api/alembic.ini ./
COPY apps/api/studio ./studio
COPY packs /srv/packs
RUN uv sync --frozen --no-dev --extra s3

RUN useradd --system --uid 10001 --home /srv studio \
    && mkdir -p /srv/data/objects && chown -R studio /srv/data
USER studio

ENV STUDIO_ENV=prod \
    STUDIO_OBJECTS_ROOT=/srv/data/objects
EXPOSE 8000

# api: bring the schema up to date, then serve. The worker overrides the command.
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn studio.main:app --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips='*'"]

# SPDX-License-Identifier: AGPL-3.0-or-later
# Studio web image. Build context: apps/web.
#   docker build --build-arg STUDIO_API_URL=http://api:8000 -t studio-web apps/web
# Next.js resolves the /api rewrite when it builds, so the API's address is a build argument.
FROM node:24-slim AS deps
WORKDIR /app
RUN corepack enable && corepack prepare pnpm@10.12.1 --activate
COPY package.json pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile

FROM deps AS build
ARG STUDIO_API_URL=http://api:8000
ENV STUDIO_API_URL=$STUDIO_API_URL \
    STUDIO_WEB_STANDALONE=1 \
    NEXT_TELEMETRY_DISABLED=1
COPY . .
RUN pnpm build

FROM node:24-slim AS run
WORKDIR /app
# Security fixes the base tag may not have yet; then drop npm, corepack and yarn: the server only runs
# `node server.js`, and npm's bundled packages (node-tar) are the image's main CVE source.
RUN apt-get update \
    && apt-get upgrade -y \
    && rm -rf /var/lib/apt/lists/* \
       /usr/local/lib/node_modules/npm /usr/local/lib/node_modules/corepack \
       /usr/local/bin/npm /usr/local/bin/npx /usr/local/bin/corepack \
       /usr/local/bin/yarn /usr/local/bin/yarnpkg /opt/yarn-*
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1 PORT=3000 HOSTNAME=0.0.0.0
COPY --from=build --chown=node /app/.next/standalone ./
COPY --from=build --chown=node /app/.next/static ./.next/static
COPY --from=build --chown=node /app/public ./public
USER node
EXPOSE 3000
CMD ["node", "server.js"]

# SPDX-License-Identifier: AGPL-3.0-or-later
# studio-blender-sandbox: headless Blender LTS for LLM-written blocking scripts (takes-and-edits 7.2).
# Build from the repository root (it copies the API's AST allowlist):
#   docker build -f apps/blender-sandbox/Dockerfile -t studio-blender-sandbox:local .
# Run it as in deploy/compose.yaml: no network, read-only root, root holding only SETUID, SETGID and
# KILL. See docs/blender-sandbox.md.
FROM debian:bookworm-slim

ARG BLENDER_SERIES=4.5
ARG BLENDER_VERSION=4.5.17
ARG BLENDER_SHA256=b7d09d1aa7c346fed1e56390e815dbf1589d47324734fbad9e2007fe75ca0b8d

RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      util-linux ffmpeg python3 ca-certificates curl xz-utils \
      libx11-6 libxi6 libxxf86vm1 libxfixes3 libxrender1 libxkbcommon0 libsm6 libice6 \
      libgl1 libegl1 libglx-mesa0 libgl1-mesa-dri libgomp1 \
 # Blender's official mirrors first: download.blender.org can crawl from build containers (about
 # 300 KB/s for 378 MB, measured from Docker on the dev box). A source that falls below 200 KB/s for
 # 30 s is dropped for the next; the pinned SHA-256 decides, whichever mirror served the file.
 && for m in https://mirrors.ocf.berkeley.edu/blender https://ftp.nluug.nl/pub/graphics/blender \
             https://ftp.halifax.rwth-aachen.de/blender https://download.blender.org; do \
      url="$m/release/Blender${BLENDER_SERIES}/blender-${BLENDER_VERSION}-linux-x64.tar.xz"; \
      echo "downloading $url"; \
      if curl -fsSL --retry 2 --connect-timeout 20 --speed-limit 200000 --speed-time 30 \
              -o /tmp/blender.tar.xz "$url" \
         && echo "${BLENDER_SHA256}  /tmp/blender.tar.xz" | sha256sum -c -; then break; fi; \
      rm -f /tmp/blender.tar.xz; \
    done \
 && test -f /tmp/blender.tar.xz \
 && tar -xJf /tmp/blender.tar.xz -C /opt && rm /tmp/blender.tar.xz \
 && mv /opt/blender-${BLENDER_VERSION}-linux-x64 /opt/blender \
 && ln -s /opt/blender/blender /usr/local/bin/blender \
 && apt-get purge -y curl xz-utils && apt-get autoremove -y \
 && rm -rf /var/lib/apt/lists/* \
 # the shared group (worker <-> runner), the default non-root user, and the uid scripts run as
 && groupadd --gid 10200 blocking \
 && useradd --uid 10200 --gid 10200 --no-create-home --shell /usr/sbin/nologin blender \
 && useradd --uid 20001 --user-group --no-create-home --shell /usr/sbin/nologin jail \
 && mkdir -p /jobs /work /srv /opt/sandbox \
 && chown root:10200 /jobs && chmod 2770 /jobs \
 && chmod 0700 /srv \
 && ln -s /work/job/out /out

COPY apps/api/studio/takes/allowlist.py /srv/allowlist.py
COPY apps/blender-sandbox/runner.py /srv/runner.py
COPY apps/blender-sandbox/jobwrap.py /opt/sandbox/jobwrap.py
RUN chmod 0600 /srv/*.py && chmod 0755 /opt/sandbox && chmod 0644 /opt/sandbox/jobwrap.py

ENV SANDBOX_JOBS=/jobs SANDBOX_JAIL_UID=20001 SANDBOX_SHARED_GID=10200 PYTHONDONTWRITEBYTECODE=1
# Non-root by default, so the image does nothing privileged unless it is run as documented; the runner
# needs uid 0 (with only SETUID, SETGID and KILL) to start each job as the jail uid.
USER blender
HEALTHCHECK --interval=10s --timeout=3s CMD python3 -c "import json,time,sys; sys.exit(0 if time.time()-json.load(open('/jobs/.runner'))['at'] < 15 else 1)"
CMD ["python3", "-I", "/srv/runner.py"]

<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
# Optional hardening

Studio needs no host changes: everything below is optional, for operators who want more isolation than
plain Docker gives. The defaults already drop privileges where it matters: the API and workers run as an
unprivileged user; the Blender sandbox has no network, a read-only root filesystem, all capabilities
dropped except the three it needs to start each job as a separate user, `no-new-privileges`, and process,
memory and CPU caps ([blender-sandbox.md](../blender-sandbox.md)).

- **AppArmor or SELinux.** Docker's default profiles stay on for every container. A tighter custom AppArmor
  profile for the `blender-sandbox` service can deny writes outside `/work`, `/jobs` and `/tmp`; load it on
  the host and add `security_opt: ["apparmor=<profile>"]` to that service in a Compose override file.
- **User namespaces.** Docker's `userns-remap` maps container root to an unprivileged host user, so the
  sandbox's start-up root is not root on the host. It is a daemon-wide setting; check other containers on
  the host still work.
- **A stronger runtime for Blender.** gVisor (`runtime: runsc`) or a microVM runtime (Kata, Firecracker)
  for the `blender-sandbox` service only.
- **Rootless Docker** for the whole stack, if your distribution supports it.
- **Network.** Keep `STUDIO_WEB_BIND=127.0.0.1` behind a proxy; only Caddy (ports 80 and 443) needs to face
  the internet. Postgres and the API publish no ports.
- **Kubernetes.** The chart sets `runAsNonRoot`, drops all capabilities and uses the runtime's default
  seccomp profile. Add a namespace Pod Security level (`baseline`, or `restricted` with the sandbox off) and
  NetworkPolicies for the rest of the namespace.

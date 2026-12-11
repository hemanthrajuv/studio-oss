# Blender blocking sandbox

Blocking renders run model-written Blender scripts. The `blender-sandbox` service renders them in a
container with no network. It shares only one volume, the jobs folder, with `worker-render`. Image:
`apps/blender-sandbox` (Blender 4.5 LTS, pinned by version and SHA-256). Compose service:
`deploy/compose.yaml`.

It needs nothing from the host beyond plain Docker: no user namespaces, no AppArmor or seccomp changes,
no privileged mode, no Docker socket. It runs on any Docker host and on Kubernetes.

## How a job runs

```
worker-render (uid 10001, group 10200)              blender-sandbox (no network)
  jobs/<id>/script.py, inputs/  ─┐
  jobs/<id>/job.json  (last)    ─┴──── jobs volume ───>  claim (.taken)
                                                          AST allowlist (refused: never runs)
                                                          setpriv -> uid 20001, no groups, no caps
                                                            fresh /work/job (0700)
                                                            prlimit: address space, CPU s, processes, file size
                                                            blender --background --factory-startup
                                                          wall clock: kill the process group, then every
                                                            process of uid 20001; delete /work/job, /tmp files
  poll result.json  <─────────────────────────────────── out/*, then result.json (last)
  read out/, delete jobs/<id>
```

The protocol is described in `apps/blender-sandbox/runner.py`. The worker's client is `VolumeSandbox` in
`apps/api/studio/takes/sandbox.py`. Runs are one at a time. The worker refuses to queue a job when the
runner's heartbeat (`jobs/.runner`) is stale. It gives up after 240 s, past the sandbox's own wall limit.

## Who can touch what

| uid / gid | is | can |
| --- | --- | --- |
| 0 in the container, holding only SETUID, SETGID, KILL | the runner | the jobs volume (owner, and group 10200); `/srv` (its code, 0700) |
| 10001, group 10200 | worker-render | the jobs volume, through group 10200 |
| 20001, no groups | a running script | only `/work/job` and `/tmp`; no network; no capabilities; no_new_privs |

The runner has no DAC override, so being root does not let it read what it does not own. The jobs
volume is mode 2770, so the script uid cannot see it. The script uid must not be 10001: the API image
already uses that uid.

## Container settings (all required)

```yaml
user: "0:0"                    # the image's default user is non-root (blender, 10200)
group_add: ["10200"]
init: true                     # reaps the orphans of killed jobs
network_mode: none
read_only: true
tmpfs: [/tmp:mode=1777,size=512m, /work:mode=1733,size=2g]
cap_drop: [ALL]
cap_add: [SETUID, SETGID, KILL]
security_opt: ["no-new-privileges:true"]
pids_limit: 512
mem_limit: 6g                  # above the per-job 4 GiB address-space limit
cpus: 4
```

Docker's default seccomp and AppArmor profiles stay on. worker-render gets `group_add: ["10200"]` and
the same volume at `STUDIO_BLOCKING_JOBS` (`/srv/blocking-jobs`).

Per-job limits, set as environment variables on the service: `SANDBOX_WALL_S` (180),
`SANDBOX_CPU_S` (120), `SANDBOX_MEMORY_BYTES` (4 GiB, address space; EEVEE under Mesa needs about this
much), `SANDBOX_PROCESSES` (128, counts every process and thread of uid 20001), and
`SANDBOX_FILE_BYTES` (256 MiB).

## Production

- **Any Docker host:** use the compose service as it is. Build from the repository root:
  `docker build -f apps/blender-sandbox/Dockerfile .`. The image copies the API's
  `studio/takes/allowlist.py`, so the sandbox repeats the API's check on every job.
- **Kubernetes:** run one Deployment (1 replica) with `securityContext: {runAsUser: 0, runAsGroup: 0,
  supplementalGroups: [10200], readOnlyRootFilesystem: true, allowPrivilegeEscalation: false,
  capabilities: {drop: [ALL], add: [SETUID, SETGID, KILL]}}`, `shareProcessNamespace: false`, and
  `emptyDir: {medium: Memory}` for `/tmp` and `/work`. Give it CPU and memory limits as above and a
  NetworkPolicy that denies all ingress and egress. Share the jobs folder with the render workers
  through a ReadWriteMany volume, with `fsGroup: 10200` on both pods, or run the sandbox as a sidecar
  in the worker pod with an `emptyDir` jobs volume. Use `tini` (or `shareProcessNamespace: false` with
  the image's runner as PID 1, which also reaps).
- **Scaling:** one runner renders one job at a time. Run more replicas on separate jobs volumes, or on
  one shared volume, since claims use `O_EXCL`.
- **Stronger isolation** is possible with gVisor (`runtime: runsc`) or a microVM runtime (Kata,
  Firecracker), and needs no change to the image.

## Tests

- Unit tests (protocol, command lines, limits, client): `uv run pytest tests/test_takes_sandbox_runner.py`.
- Live tests on a Docker host. They cover a still and an animatic through the service, a refused
  script, the wall clock, no network, no access to other jobs or the service, a fork bomb, a memory
  hog, the CPU limit, and detached children:
  `STUDIO_SANDBOX_LIVE=<ssh target> uv run pytest tests/test_takes_sandbox_live.py`
  (image: `STUDIO_SANDBOX_LIVE_IMAGE`; the API's `sandbox.py` under `STUDIO_SANDBOX_LIVE_DIR`).

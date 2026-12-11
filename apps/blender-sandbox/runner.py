# SPDX-License-Identifier: AGPL-3.0-or-later
"""blender-sandbox runner: renders LLM-written Blender blocking scripts in a container with no network
(takes-and-edits 7.2, blender-blocking spec "Runs in a sandbox").

The render worker and this service share one volume, the jobs folder. There is no HTTP and no socket:

    worker writes   jobs/<id>/script.py, jobs/<id>/inputs/*   then jobs/<id>/job.json (last, by rename)
    runner writes   jobs/<id>/.taken (claim), jobs/<id>/out/*, then jobs/<id>/result.json (last, by rename)
    worker polls    result.json until its timeout, reads out/, deletes jobs/<id>
    runner beats    jobs/.runner every few seconds (the worker refuses to queue when it is stale)

`<id>` is 32 lowercase hex characters. job.json: {"version": 1, "render_kind": "still"|"animatic",
"fps": int, "timeout_s": int?}. result.json: {"version": 1, "state": "ok"|"failed"|"timed_out"|"refused",
"error", "log", "wall_s", "outputs": [{"name", "content_type", "file", "bytes", "sha256"}]}.

Per job, one at a time: the AST allowlist (the API's own `allowlist.py`, copied into the image) runs
first; a refused script never starts. Otherwise the runner starts `jobwrap.py` under
`setpriv --reuid/--regid <jail uid> --clear-groups --inh-caps=-all --no-new-privs`, sends it the script
and inputs on stdin, and gets the outputs back on stdout. jobwrap makes a fresh /work/job (mode 0700,
owned by the jail uid) and runs Blender under prlimit (address space, CPU seconds, processes, file size).
At the wall limit the runner kills the process group and then every process of the jail uid. Before and
after each job it kills leftovers of the jail uid and has jobwrap delete /work/job and its /tmp files.

Separation: the runner is root holding only SETUID, SETGID and KILL (no DAC override, no chown), and
reaches the jobs volume through the shared group (`SANDBOX_SHARED_GID`). The jail uid is in no group, the
jobs volume is mode 2770 and the runner's files are root-only, so a script cannot read other jobs, the
volume, or the service. The jail uid must differ from the worker's uid (the API image runs as 10001).
"""
from __future__ import annotations

import base64
import dataclasses
import hashlib
import json
import os
import pathlib
import re
import signal
import subprocess
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import allowlist  # noqa: E402  (apps/api/studio/takes/allowlist.py, copied in by the Dockerfile)

ID_RE = re.compile(r"^[0-9a-f]{32}$")
MAX_SCRIPT_BYTES = 64 * 1024
MAX_INPUT_BYTES = 32 * 1024 * 1024
MAX_OUTPUT_BYTES = 64 * 1024 * 1024
LOG_TAIL = 4000
HEARTBEAT = ".runner"
# the only files a job may return, with the content type the runner (not the jail) assigns
OUTPUT_TYPES = {"still.png": "image/png", "animatic.mp4": "video/mp4"}
WRAPPER = os.environ.get("SANDBOX_WRAPPER", "/opt/sandbox/jobwrap.py")
PYTHON = os.environ.get("SANDBOX_PYTHON", "/usr/bin/python3")


@dataclasses.dataclass(frozen=True)
class Limits:
    cpu_s: int = 120             # RLIMIT_CPU
    memory_bytes: int = 4 << 30  # RLIMIT_AS (EEVEE under Mesa needs about 4 GiB of address space)
    processes: int = 128         # RLIMIT_NPROC (counts every process of the jail uid)
    file_bytes: int = 256 << 20  # RLIMIT_FSIZE
    wall_s: int = 180            # wall clock for the whole job

    @classmethod
    def from_env(cls) -> Limits:
        d = cls()
        return cls(cpu_s=int(os.environ.get("SANDBOX_CPU_S", d.cpu_s)),
                   memory_bytes=int(os.environ.get("SANDBOX_MEMORY_BYTES", d.memory_bytes)),
                   processes=int(os.environ.get("SANDBOX_PROCESSES", d.processes)),
                   file_bytes=int(os.environ.get("SANDBOX_FILE_BYTES", d.file_bytes)),
                   wall_s=int(os.environ.get("SANDBOX_WALL_S", d.wall_s)))


@dataclasses.dataclass(frozen=True)
class Config:
    jobs: pathlib.Path = pathlib.Path(os.environ.get("SANDBOX_JOBS", "/jobs"))
    jail_uid: int = int(os.environ.get("SANDBOX_JAIL_UID", "20001"))
    shared_gid: int = int(os.environ.get("SANDBOX_SHARED_GID", "10200"))
    limits: Limits = dataclasses.field(default_factory=Limits.from_env)


class JobError(Exception):
    """The job folder is malformed; the job fails with this text."""


# --- command lines (pure, read by the tests) --------------------------------------------------------

def jail_argv(argv: list[str], uid: int) -> list[str]:
    """Run `argv` as `uid` with no groups, no capabilities and no_new_privs. The runner is root, so
    changing uid also clears the permitted and effective capability sets."""
    return ["setpriv", f"--reuid={uid}", f"--regid={uid}", "--clear-groups", "--inh-caps=-all",
            "--no-new-privs", "--", *argv]


def wrapper_argv(uid: int) -> list[str]:
    return jail_argv([PYTHON, "-I", WRAPPER], uid)


def cleanup_argv(uid: int) -> list[str]:
    return jail_argv([PYTHON, "-I", WRAPPER, "--cleanup"], uid)


# --- processes ----------------------------------------------------------------------------------

def uid_pids(uid: int, proc: pathlib.Path = pathlib.Path("/proc")) -> list[int]:
    """Live processes whose real uid is `uid` (zombies are left to `collect_zombies`)."""
    pids = []
    for d in proc.iterdir():
        if not d.name.isdigit():
            continue
        try:
            fields = dict(line.split(":", 1) for line in (d / "status").read_text().splitlines() if ":" in line)
            if int(fields["Uid"].split()[0]) == uid and not fields.get("State", "").strip().startswith("Z"):
                pids.append(int(d.name))
        except (OSError, ValueError, KeyError, IndexError):
            continue
    return pids


def collect_zombies() -> int:
    """Reap exited children. Orphans of a killed job are re-parented to PID 1; when the runner is PID 1
    (no `init: true`) it must reap them, or they keep counting against the jail uid's process limit."""
    n = 0
    while True:
        try:
            pid, _ = os.waitpid(-1, os.WNOHANG)
        except ChildProcessError:
            return n
        if pid == 0:
            return n
        n += 1


def reap(uid: int, rounds: int = 40) -> int:
    """SIGKILL every process of the jail uid, including ones that left the process group (setsid,
    double fork), and reap what is left. Returns how many were killed."""
    killed = 0
    for _ in range(rounds):
        collect_zombies()
        pids = uid_pids(uid)
        if not pids:
            break
        for pid in pids:
            try:
                os.kill(pid, signal.SIGKILL)
                killed += 1
            except ProcessLookupError:
                pass
        time.sleep(0.05)
    collect_zombies()
    return killed


def spawn(argv: list[str], stdin: bytes, wall_s: float) -> tuple[int | None, bytes, bytes]:
    """Run in a new session; at `wall_s` kill the group. Returns (code or None on timeout, out, err)."""
    p = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         start_new_session=True, env={"PATH": "/usr/local/bin:/usr/bin:/bin"}, cwd="/")
    try:
        out, err = p.communicate(stdin, timeout=wall_s)
        return p.returncode, out, err
    except subprocess.TimeoutExpired:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        out, err = p.communicate()
        return None, out, err


# --- jobs -------------------------------------------------------------------------------------

def pending(jobs: pathlib.Path) -> list[pathlib.Path]:
    found = []
    for d in jobs.iterdir():
        if ID_RE.match(d.name) and d.is_dir() and not d.is_symlink() and (d / "job.json").is_file() \
                and not (d / ".taken").exists() and not (d / "result.json").exists():
            found.append(d)
    return sorted(found, key=lambda d: (d / "job.json").stat().st_mtime)


def claim(d: pathlib.Path) -> bool:
    try:
        os.close(os.open(d / ".taken", os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o660))
        return True
    except FileExistsError:
        return False


def _regular(p: pathlib.Path, limit: int) -> bytes:
    if p.is_symlink() or not p.is_file():
        raise JobError(f"{p.name} is not a regular file")
    if p.stat().st_size > limit:
        raise JobError(f"{p.name} is too large")
    return p.read_bytes()


def load_job(d: pathlib.Path, limits: Limits) -> dict:
    try:
        spec = json.loads(_regular(d / "job.json", 4096))
    except ValueError as e:
        raise JobError("job.json is not valid JSON") from e
    if not isinstance(spec, dict) or spec.get("version") != 1:
        raise JobError("job.json has an unknown version")
    kind = spec.get("render_kind", "still")
    if kind not in ("still", "animatic"):
        raise JobError(f"unknown render kind {kind!r}")
    fps = spec.get("fps", 24)
    if not isinstance(fps, int) or not 1 <= fps <= 60:
        raise JobError("fps must be 1-60")
    wall = limits.wall_s
    asked = spec.get("timeout_s")
    if isinstance(asked, int) and 0 < asked < wall:      # a caller may only lower the limit
        wall = asked
    script = _regular(d / "script.py", MAX_SCRIPT_BYTES).decode("utf-8", "replace")
    inputs, total = {}, 0
    if (d / "inputs").is_dir():
        for f in sorted((d / "inputs").iterdir()):
            if not re.match(r"^[A-Za-z0-9._-]{1,64}$", f.name) or f.name.startswith("."):
                raise JobError(f"bad input name {f.name!r}")
            data = _regular(f, MAX_INPUT_BYTES)
            total += len(data)
            if total > MAX_INPUT_BYTES:
                raise JobError("the inputs are too large")
            inputs[f.name] = base64.b64encode(data).decode("ascii")
    return {"script": script, "inputs": inputs, "render_kind": kind, "fps": fps,
            "limits": dataclasses.asdict(dataclasses.replace(limits, wall_s=wall))}


def run_job(d: pathlib.Path, cfg: Config, *, spawn_fn=spawn) -> dict:
    """Run one claimed job; returns the result (outputs still base64, see `write_result`)."""
    started = time.monotonic()

    def done(state, error=None, log="", outputs=()):
        return {"version": 1, "state": state, "error": error, "log": log[-LOG_TAIL:],
                "wall_s": round(time.monotonic() - started, 3), "outputs": list(outputs)}

    try:
        job = load_job(d, cfg.limits)
    except (JobError, OSError) as e:
        return done("failed", f"bad job: {e}")
    problems = allowlist.check(job["script"])
    if problems:
        return done("refused", f"Refused before running: {problems[0]}")
    code, out, err = spawn_fn(wrapper_argv(cfg.jail_uid), json.dumps(job).encode(), job["limits"]["wall_s"])
    if code is None:
        return done("timed_out", "timed out", err.decode("utf-8", "replace"))
    if code != 0:
        return done("failed", f"the job wrapper exited with code {code}", err.decode("utf-8", "replace"))
    try:
        res = json.loads(out)
        if not isinstance(res, dict):
            raise ValueError("not an object")
    except ValueError:
        return done("failed", "the job wrapper returned no result", err.decode("utf-8", "replace"))
    log = str(res.get("log") or "")
    outputs, total, seen = [], 0, set()
    for o in res.get("outputs") or []:
        name = o.get("name") if isinstance(o, dict) else None
        if name not in OUTPUT_TYPES or name in seen:
            continue
        try:
            data = base64.b64decode(o.get("data_b64") or "", validate=True)
        except (ValueError, TypeError):
            return done("failed", "the job wrapper returned a malformed render", log)
        total += len(data)
        if total > MAX_OUTPUT_BYTES:
            return done("failed", "the render is too large", log)
        seen.add(name)
        outputs.append({"name": name, "content_type": OUTPUT_TYPES[name],
                        "data_b64": base64.b64encode(data).decode("ascii")})
    state = res.get("state") if res.get("state") in ("ok", "failed") else "failed"
    error = res.get("error") if isinstance(res.get("error"), str) else None
    if state == "ok" and not outputs:
        return done("failed", "the script rendered nothing to /out", log)
    return done(state, error, log, outputs)


def _write_new(path: pathlib.Path, data: bytes) -> None:
    """Create a file that must not exist yet and never through a symlink (the job folder is the worker's)."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o660)
    with os.fdopen(fd, "wb") as f:
        f.write(data)


def write_result(d: pathlib.Path, result: dict) -> None:
    """Outputs into out/, then result.json by rename, so the worker never reads a half-written job."""
    files = []
    out = d / "out"
    if result["outputs"]:
        out.mkdir(mode=0o770)                 # fails if anything (a symlink included) is already there
    for o in result["outputs"]:
        name = o["name"]
        if name not in OUTPUT_TYPES:
            continue
        data = base64.b64decode(o["data_b64"], validate=True)
        _write_new(out / name, data)
        files.append({"name": name, "content_type": OUTPUT_TYPES[name], "file": f"out/{name}",
                      "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()})
    body = {**result, "outputs": files}
    tmp = d / ".result.json.tmp"
    if tmp.is_symlink() or tmp.exists():
        tmp.unlink()
    _write_new(tmp, json.dumps(body).encode())
    os.replace(tmp, d / "result.json")


def scrub(cfg: Config) -> None:
    """Kill leftovers of the jail uid and delete its work folder and /tmp files."""
    reap(cfg.jail_uid)
    subprocess.run(cleanup_argv(cfg.jail_uid), stdin=subprocess.DEVNULL, capture_output=True, timeout=60,
                   env={"PATH": "/usr/local/bin:/usr/bin:/bin"}, cwd="/")
    reap(cfg.jail_uid)


def prepare(cfg: Config) -> None:
    """The jobs volume: owned by the runner, group-shared with the worker, no access for anyone else."""
    os.umask(0o007)
    if os.getuid() != 0:
        sys.exit("blender-sandbox must start as root holding SETUID, SETGID and KILL (see docs/blender-sandbox.md)")
    if cfg.jail_uid in (0, os.getuid()):
        sys.exit("SANDBOX_JAIL_UID must be a dedicated uid")
    st = cfg.jobs.stat()
    if st.st_uid == 0:
        os.chown(cfg.jobs, -1, cfg.shared_gid)   # allowed: the runner owns it and is in that group
        os.chmod(cfg.jobs, 0o2770)
    if (cfg.jobs.stat().st_mode & 0o007) != 0:
        sys.exit(f"{cfg.jobs} must give others no access (mode 2770)")


def beat(cfg: Config) -> None:
    tmp = cfg.jobs / ".runner.tmp"
    tmp.write_text(json.dumps({"pid": os.getpid(), "at": time.time()}))
    os.replace(tmp, cfg.jobs / HEARTBEAT)


def serve(cfg: Config | None = None, poll_s: float = 0.5) -> None:
    cfg = cfg or Config()
    prepare(cfg)
    scrub(cfg)
    last = 0.0
    sys.stderr.write(f"blender-sandbox: watching {cfg.jobs}, jail uid {cfg.jail_uid}, {cfg.limits}\n")
    while True:
        if time.monotonic() - last > 2:
            beat(cfg)
            last = time.monotonic()
        for d in pending(cfg.jobs):
            if not claim(d):
                continue
            sys.stderr.write(f"job {d.name}: start\n")
            try:
                result = run_job(d, cfg)
            except Exception as e:  # noqa: BLE001 - a broken job must not stop the service
                result = {"version": 1, "state": "failed", "error": f"sandbox error: {type(e).__name__}",
                          "log": "", "wall_s": 0, "outputs": []}
            finally:
                scrub(cfg)
            try:
                if d.is_dir():                      # the worker may have given up and removed it
                    write_result(d, result)
            except Exception as e:  # noqa: BLE001 - one bad result must not stop the service
                sys.stderr.write(f"job {d.name}: could not write the result: {type(e).__name__}\n")
                try:
                    write_result(d, {**result, "state": "failed", "outputs": [],
                                     "error": "the sandbox could not write the render"})
                except Exception:  # noqa: BLE001
                    pass
            sys.stderr.write(f"job {d.name}: {result['state']} in {result['wall_s']} s\n")
            beat(cfg)
            last = time.monotonic()
        time.sleep(poll_s)


if __name__ == "__main__":
    serve()

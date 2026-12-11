# SPDX-License-Identifier: AGPL-3.0-or-later
"""blender-sandbox job wrapper. Runs as the jail uid (started by runner.py under setpriv), never as root.

    jobwrap.py            read {script, inputs, render_kind, fps, limits} on stdin, make a fresh /work/job,
                          run Blender (and ffmpeg for an animatic) under prlimit, print the result as JSON
    jobwrap.py --cleanup  delete /work/job and this uid's files in /tmp

/out in the image is a symlink to /work/job/out, so scripts write /out/still.png or /out/frames/.
The runner enforces the wall clock; prlimit enforces address space, CPU seconds, processes and file size.
"""
from __future__ import annotations

import base64
import json
import os
import pathlib
import shutil
import subprocess
import sys

WORK = pathlib.Path(os.environ.get("SANDBOX_JOB_DIR", "/work/job"))
TMP_ROOT = os.environ.get("SANDBOX_TMP_ROOT", "/tmp")
BLENDER = os.environ.get("SANDBOX_BLENDER", "blender")
LOG_TAIL = 4000


def prlimit_argv(limits: dict) -> list[str]:
    return ["prlimit", f"--as={limits['memory_bytes']}", f"--cpu={limits['cpu_s']}",
            f"--nproc={limits['processes']}", f"--fsize={limits['file_bytes']}", "--core=0", "--"]


def blender_argv(script: pathlib.Path) -> list[str]:
    return [BLENDER, "--background", "--factory-startup", "--disable-autoexec", "--python-exit-code", "3",
            "--python", str(script)]


def ffmpeg_argv(fps: int, frames: pathlib.Path, out: pathlib.Path) -> list[str]:
    return ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-framerate", str(fps),
            "-pattern_type", "glob", "-i", str(frames / "*.png"), "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-movflags", "+faststart", str(out)]


def cleanup() -> None:
    shutil.rmtree(WORK, ignore_errors=True)
    me = os.getuid()
    for root, dirs, files in os.walk(TMP_ROOT, topdown=False):
        for name in files + dirs:
            p = os.path.join(root, name)
            try:
                if os.lstat(p).st_uid == me:
                    os.rmdir(p) if os.path.isdir(p) and not os.path.islink(p) else os.unlink(p)
            except OSError:
                pass


def emit(state: str, error: str | None = None, log: str = "", outputs=()) -> None:
    sys.stdout.write(json.dumps({"state": state, "error": error, "log": log[-LOG_TAIL:],
                                 "outputs": list(outputs)}))
    sys.stdout.flush()


def run(job: dict) -> None:
    os.umask(0o077)
    WORK.mkdir(mode=0o700)                       # fresh: fails if a previous job left it behind
    out, home, tmp, inputs = WORK / "out", WORK / "home", WORK / "tmp", WORK / "inputs"
    for d in (out, out / "frames", home, tmp, inputs):
        d.mkdir(parents=True)
    script = WORK / "script.py"
    script.write_text(job["script"], "utf-8")
    for name, b64 in (job.get("inputs") or {}).items():
        (inputs / name).write_bytes(base64.b64decode(b64))
    env = {"HOME": str(home), "TMPDIR": str(tmp), "PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8"}
    limits = job["limits"]
    log_path = WORK / "log.txt"
    with open(log_path, "wb") as log:
        code = subprocess.run(prlimit_argv(limits) + blender_argv(script), stdin=subprocess.DEVNULL,
                              stdout=log, stderr=subprocess.STDOUT, env=env, cwd=tmp).returncode
    text = log_path.read_text("utf-8", "replace")
    if code != 0:
        return emit("failed", f"blender exited with code {code}", text)
    frames = sorted((out / "frames").glob("*.png"))
    if job.get("render_kind") == "animatic" and frames:
        with open(log_path, "ab") as log:
            fcode = subprocess.run(prlimit_argv(limits) + ffmpeg_argv(job.get("fps", 24), out / "frames",
                                                                      out / "animatic.mp4"),
                                   stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, env=env,
                                   cwd=tmp).returncode
        text = log_path.read_text("utf-8", "replace")
        if fcode != 0:
            return emit("failed", "encoding the animatic failed", text)
    found = []
    for name, ctype in (("animatic.mp4", "video/mp4"), ("still.png", "image/png")):
        f = out / name
        if name == "still.png" and not f.exists() and frames:
            f = frames[len(frames) // 2]          # an animatic's still is its middle frame
        if f.is_file() and not f.is_symlink():
            found.append({"name": name, "content_type": ctype,
                          "data_b64": base64.b64encode(f.read_bytes()).decode("ascii")})
    emit("ok", None, text, found)


def main() -> None:
    if sys.argv[1:] == ["--cleanup"]:
        return cleanup()
    try:
        job = json.load(sys.stdin)
    except ValueError:
        return emit("failed", "the job could not be read")
    try:
        run(job)
    except OSError as e:
        emit("failed", f"job setup failed: {type(e).__name__}")


if __name__ == "__main__":
    main()

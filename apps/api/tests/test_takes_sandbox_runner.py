# SPDX-License-Identifier: AGPL-3.0-or-later
"""The Docker-native blender-sandbox (apps/blender-sandbox, takes-and-edits 7.2): the jobs-folder protocol,
the per-job command lines and limits, and the worker's client. Blender is replaced by a stand-in program;
the jail itself (setpriv, prlimit, no network) is exercised by test_takes_sandbox_live.py on a Docker
host."""
from __future__ import annotations

import base64
import contextlib
import hashlib
import importlib.util
import io
import json
import os
import pathlib
import stat
import sys
import threading
import time

import pytest

from studio.takes import allowlist as api_allowlist
from studio.takes import sandbox as client

ROOT = pathlib.Path(__file__).resolve().parents[3]
SVC = ROOT / "apps" / "blender-sandbox"
GOOD = "import bpy\nbpy.ops.render.render(write_still=True)\n"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(f"blender_sandbox_{name}", SVC / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


sys.modules.setdefault("allowlist", api_allowlist)   # the image copies the API's allowlist next to runner.py
runner = _load("runner")
jobwrap = _load("jobwrap")


def _cfg(jobs: pathlib.Path, **limits) -> runner.Config:
    return runner.Config(jobs=jobs, jail_uid=20001, shared_gid=10200, limits=runner.Limits(**limits))


def _job(jobs: pathlib.Path, script: str = GOOD, spec: dict | None = None, name: str = "a" * 32) -> pathlib.Path:
    d = jobs / name
    d.mkdir()
    (d / "script.py").write_text(script)
    (d / "job.json").write_text(json.dumps(spec if spec is not None else {"version": 1, "render_kind": "still", "fps": 24}))
    return d


def _png() -> str:
    return base64.b64encode(client.tiny_png()).decode()


# --- command lines and limits --------------------------------------------------------------------------

def test_jobs_run_as_the_jail_uid_with_no_groups_capabilities_or_new_privileges():
    argv = runner.wrapper_argv(20001)
    assert argv[:7] == ["setpriv", "--reuid=20001", "--regid=20001", "--clear-groups", "--inh-caps=-all",
                        "--no-new-privs", "--"]
    assert argv[-1] == runner.WRAPPER and "-I" in argv
    assert runner.cleanup_argv(20001)[-1] == "--cleanup"


def test_blender_runs_under_prlimit_with_every_limit():
    lim = {"memory_bytes": 2 << 30, "cpu_s": 120, "processes": 128, "file_bytes": 256 << 20}
    argv = jobwrap.prlimit_argv(lim)
    assert argv == ["prlimit", f"--as={2 << 30}", "--cpu=120", "--nproc=128", f"--fsize={256 << 20}", "--core=0", "--"]


def test_blender_is_headless_factory_and_reports_script_errors():
    argv = jobwrap.blender_argv(pathlib.Path("/work/job/script.py"))
    for flag in ("--background", "--factory-startup", "--disable-autoexec"):
        assert flag in argv
    assert argv[argv.index("--python-exit-code") + 1] == "3"
    assert argv[-2:] == ["--python", "/work/job/script.py"]


def test_limits_come_from_the_environment(monkeypatch):
    monkeypatch.setenv("SANDBOX_WALL_S", "30")
    monkeypatch.setenv("SANDBOX_PROCESSES", "64")
    lim = runner.Limits.from_env()
    assert (lim.wall_s, lim.processes, lim.cpu_s) == (30, 64, 120)


# --- reading a job -------------------------------------------------------------------------------------

def test_a_job_is_read_with_its_inputs_and_limits(tmp_path):
    d = _job(tmp_path)
    (d / "inputs").mkdir()
    (d / "inputs" / "plate.png").write_bytes(b"png")
    job = runner.load_job(d, runner.Limits())
    assert job["script"] == GOOD and job["render_kind"] == "still" and job["fps"] == 24
    assert base64.b64decode(job["inputs"]["plate.png"]) == b"png"
    assert job["limits"]["wall_s"] == 180


def test_a_caller_can_only_lower_the_wall_limit(tmp_path):
    lower = runner.load_job(_job(tmp_path, spec={"version": 1, "timeout_s": 5}, name="b" * 32), runner.Limits())
    higher = runner.load_job(_job(tmp_path, spec={"version": 1, "timeout_s": 9999}, name="c" * 32), runner.Limits())
    assert lower["limits"]["wall_s"] == 5 and higher["limits"]["wall_s"] == 180


@pytest.mark.parametrize("spec, says", [
    ({"version": 2}, "unknown version"),
    ({"version": 1, "render_kind": "shell"}, "unknown render kind"),
    ({"version": 1, "fps": 0}, "fps"),
    ({"version": 1, "fps": "24"}, "fps"),
    ([1], "unknown version"),
])
def test_bad_job_specs_are_refused(tmp_path, spec, says):
    with pytest.raises(runner.JobError, match=says):
        runner.load_job(_job(tmp_path, spec=spec), runner.Limits())


def test_symlinks_and_oversized_files_are_refused(tmp_path):
    secret = tmp_path / "secret"
    secret.write_text("x")
    d = _job(tmp_path)
    (d / "script.py").unlink()
    (d / "script.py").symlink_to(secret)
    with pytest.raises(runner.JobError, match="not a regular file"):
        runner.load_job(d, runner.Limits())
    big = _job(tmp_path, script="#" * (runner.MAX_SCRIPT_BYTES + 1), name="d" * 32)
    with pytest.raises(runner.JobError, match="too large"):
        runner.load_job(big, runner.Limits())


@pytest.mark.parametrize("name", [".hidden", "a b", "x" * 65])
def test_bad_input_names_are_refused(tmp_path, name):
    d = _job(tmp_path)
    (d / "inputs").mkdir()
    try:
        (d / "inputs" / name).write_bytes(b"1")
    except OSError:
        pytest.skip("the filesystem refuses this name itself")
    if not (d / "inputs" / name).resolve().parent == (d / "inputs").resolve():
        pytest.skip("the name escaped the folder at write time")
    with pytest.raises(runner.JobError, match="bad input name"):
        runner.load_job(d, runner.Limits())


def test_only_complete_unclaimed_hex_jobs_are_pending(tmp_path):
    ok = _job(tmp_path, name="1" * 32)
    _job(tmp_path, name="not-a-job-id-at-all-xxxxxxxxxxxx")          # wrong name
    (tmp_path / ("2" * 32)).mkdir()                                    # job.json not written yet
    (tmp_path / ("3" * 32)).symlink_to(ok)                             # a symlinked job
    taken = _job(tmp_path, name="4" * 32)
    (taken / ".taken").touch()
    done = _job(tmp_path, name="5" * 32)
    (done / "result.json").write_text("{}")
    assert runner.pending(tmp_path) == [ok]


def test_only_live_processes_of_the_jail_uid_are_found(tmp_path):
    for pid, uid, state in [(10, 20001, "S (sleeping)"), (11, 20001, "Z (zombie)"), (12, 0, "R (running)"),
                            (13, 20001, "R (running)")]:
        (tmp_path / str(pid)).mkdir()
        (tmp_path / str(pid) / "status").write_text(f"Name:\tx\nState:\t{state}\nUid:\t{uid}\t{uid}\t{uid}\t{uid}\n")
    (tmp_path / "self").mkdir()
    (tmp_path / "14").mkdir()                                         # vanished mid-scan
    assert sorted(runner.uid_pids(20001, tmp_path)) == [10, 13]


def test_a_job_is_claimed_once(tmp_path):
    d = _job(tmp_path)
    assert runner.claim(d) is True
    assert runner.claim(d) is False


# --- running a job (stand-in spawn) ----------------------------------------------------------------------

class Spawn:
    def __init__(self, reply=None, code=0, timeout=False):
        self.reply, self.code, self.timeout, self.calls = reply, code, timeout, []

    def __call__(self, argv, stdin, wall_s):
        self.calls.append({"argv": argv, "job": json.loads(stdin), "wall_s": wall_s})
        if self.timeout:
            return None, b"", b"still rendering"
        return self.code, json.dumps(self.reply).encode() if self.reply is not None else b"garbage", b"stderr"


def test_a_refused_script_never_starts(tmp_path):
    spawn = Spawn()
    res = runner.run_job(_job(tmp_path, script="import socket\n"), _cfg(tmp_path), spawn_fn=spawn)
    assert res["state"] == "refused" and res["error"].startswith("Refused before running:")
    assert spawn.calls == []


def test_the_wrapper_gets_the_job_and_the_limits(tmp_path):
    spawn = Spawn({"state": "ok", "log": "Blender quit", "outputs": [
        {"name": "still.png", "content_type": "image/png", "data_b64": _png()}]})
    res = runner.run_job(_job(tmp_path, spec={"version": 1, "timeout_s": 7}), _cfg(tmp_path), spawn_fn=spawn)
    assert res["state"] == "ok" and [o["name"] for o in res["outputs"]] == ["still.png"]
    call = spawn.calls[0]
    assert call["argv"][:2] == ["setpriv", "--reuid=20001"] and call["wall_s"] == 7
    assert call["job"]["script"] == GOOD and call["job"]["limits"]["processes"] == 128


def test_the_wall_limit_times_a_job_out(tmp_path):
    res = runner.run_job(_job(tmp_path), _cfg(tmp_path), spawn_fn=Spawn(timeout=True))
    assert res["state"] == "timed_out" and res["error"] == "timed out" and res["outputs"] == []


def test_a_crashed_wrapper_fails_the_job(tmp_path):
    res = runner.run_job(_job(tmp_path), _cfg(tmp_path), spawn_fn=Spawn(None, code=137))
    assert res["state"] == "failed" and "code 137" in res["error"]


def test_only_known_outputs_are_kept_and_nothing_rendered_fails(tmp_path):
    spawn = Spawn({"state": "ok", "outputs": [
        {"name": "../../etc/passwd", "content_type": "text/plain", "data_b64": "eA=="},
        {"name": "runner.py", "content_type": "text/plain", "data_b64": "eA=="}]})
    res = runner.run_job(_job(tmp_path), _cfg(tmp_path), spawn_fn=spawn)
    assert res["state"] == "failed" and res["error"] == "the script rendered nothing to /out"


def test_a_wrapper_cannot_claim_an_unknown_state(tmp_path):
    spawn = Spawn({"state": "approved", "outputs": [
        {"name": "still.png", "content_type": "image/png", "data_b64": _png()}]})
    assert runner.run_job(_job(tmp_path), _cfg(tmp_path), spawn_fn=spawn)["state"] == "failed"


def test_the_jail_cannot_choose_the_content_type(tmp_path):
    spawn = Spawn({"state": "ok", "outputs": [
        {"name": "still.png", "content_type": "text/html", "data_b64": _png()}]})
    res = runner.run_job(_job(tmp_path), _cfg(tmp_path), spawn_fn=spawn)
    assert res["state"] == "ok" and res["outputs"][0]["content_type"] == "image/png"


def test_a_malformed_render_fails_the_job(tmp_path):
    spawn = Spawn({"state": "ok", "outputs": [{"name": "still.png", "data_b64": "not base64!!"}]})
    res = runner.run_job(_job(tmp_path), _cfg(tmp_path), spawn_fn=spawn)
    assert res["state"] == "failed" and res["error"] == "the job wrapper returned a malformed render"


def test_a_wrapper_that_exits_non_zero_fails_even_with_a_result(tmp_path):
    spawn = Spawn({"state": "ok", "outputs": [{"name": "still.png", "data_b64": _png()}]}, code=1)
    res = runner.run_job(_job(tmp_path), _cfg(tmp_path), spawn_fn=spawn)
    assert res["state"] == "failed" and "code 1" in res["error"]


def test_the_result_is_written_after_the_outputs(tmp_path):
    d = _job(tmp_path)
    png = client.tiny_png()
    runner.write_result(d, {"version": 1, "state": "ok", "error": None, "log": "", "wall_s": 1.0, "outputs": [
        {"name": "still.png", "content_type": "image/png", "data_b64": base64.b64encode(png).decode()}]})
    body = json.loads((d / "result.json").read_text())
    assert body["outputs"] == [{"name": "still.png", "content_type": "image/png", "file": "out/still.png",
                                "bytes": len(png), "sha256": hashlib.sha256(png).hexdigest()}]
    assert (d / "out" / "still.png").read_bytes() == png
    assert not (d / ".result.json.tmp").exists()


def test_the_result_is_never_written_through_a_planted_symlink(tmp_path):
    d = _job(tmp_path)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (d / "out").symlink_to(elsewhere)
    ok = {"version": 1, "state": "ok", "error": None, "log": "", "wall_s": 1.0,
          "outputs": [{"name": "still.png", "content_type": "image/png", "data_b64": _png()}]}
    with pytest.raises(FileExistsError):
        runner.write_result(d, ok)
    assert list(elsewhere.iterdir()) == []
    (d / "out").unlink()
    (d / ".result.json.tmp").symlink_to(tmp_path / "victim")
    runner.write_result(d, {**ok, "outputs": []})
    assert not (tmp_path / "victim").exists() and json.loads((d / "result.json").read_text())["state"] == "ok"


# --- the job wrapper (Blender replaced by a stand-in) ---------------------------------------------------

STAND_IN = """#!{py}
import os, sys, pathlib
script = pathlib.Path(sys.argv[sys.argv.index("--python") + 1]).read_text()
out = pathlib.Path(os.environ["HOME"]).parent / "out"
if "CRASH" in script:
    sys.exit(3)
if "FRAMES" in script:
    for i in range(3):
        (out / "frames" / f"{{i:04d}}.png").write_bytes(bytes.fromhex("{png}"))
else:
    (out / "still.png").write_bytes(bytes.fromhex("{png}"))
print("Blender quit")
"""


@pytest.fixture
def wrap(tmp_path, monkeypatch):
    fake = tmp_path / "blender"
    fake.write_text(STAND_IN.format(py=sys.executable, png=client.tiny_png().hex()))
    fake.chmod(0o755)
    monkeypatch.setattr(jobwrap, "WORK", tmp_path / "work" / "job")
    monkeypatch.setattr(jobwrap, "BLENDER", str(fake))
    monkeypatch.setattr(jobwrap, "TMP_ROOT", str(tmp_path / "tmp"))
    monkeypatch.setattr(jobwrap, "prlimit_argv", lambda limits: [])   # prlimit is Linux-only
    (tmp_path / "work").mkdir()

    def run(script: str, kind: str = "still") -> dict:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            jobwrap.run({"script": script, "inputs": {"plate.png": base64.b64encode(b"p").decode()},
                         "render_kind": kind, "fps": 24, "limits": {}})
        return json.loads(buf.getvalue())

    return run


def test_the_wrapper_makes_a_private_job_folder_and_returns_the_still(wrap):
    res = wrap(GOOD)
    assert res["state"] == "ok" and "Blender quit" in res["log"]
    assert base64.b64decode(res["outputs"][0]["data_b64"]) == client.tiny_png()
    job = jobwrap.WORK
    assert stat.S_IMODE(job.stat().st_mode) == 0o700
    assert (job / "inputs" / "plate.png").read_bytes() == b"p"


def test_the_wrapper_refuses_to_reuse_a_left_over_folder(wrap):
    wrap(GOOD)
    with pytest.raises(FileExistsError):
        wrap(GOOD)


def test_a_script_error_fails_the_job(wrap):
    res = wrap("CRASH")
    assert res["state"] == "failed" and res["error"] == "blender exited with code 3" and res["outputs"] == []


def test_cleanup_removes_the_job_folder_and_only_this_uids_tmp_files(wrap, tmp_path):
    wrap(GOOD)
    (tmp_path / "tmp" / "d").mkdir(parents=True)
    (tmp_path / "tmp" / "d" / "f").write_text("x")
    jobwrap.cleanup()
    assert not jobwrap.WORK.exists()
    assert list((tmp_path / "tmp").iterdir()) == []


# --- the worker's client ------------------------------------------------------------------------------

def _beat(jobs: pathlib.Path, at: float | None = None) -> None:
    (jobs / ".runner").write_text(json.dumps({"pid": 1, "at": time.time() if at is None else at}))


def _serve_once(jobs: pathlib.Path, spawn) -> threading.Thread:
    """One pass of the runner's loop in a thread, with a stand-in spawn."""
    def loop():
        for _ in range(200):
            for d in runner.pending(jobs):
                if runner.claim(d):
                    runner.write_result(d, runner.run_job(d, _cfg(jobs), spawn_fn=spawn))
                    return
            time.sleep(0.02)
    t = threading.Thread(target=loop, daemon=True)
    t.start()
    return t


def test_the_worker_and_runner_round_trip_through_the_jobs_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(client, "POLL_S", 0.02)
    _beat(tmp_path)
    t = _serve_once(tmp_path, Spawn({"state": "ok", "log": "ok", "outputs": [
        {"name": "still.png", "content_type": "image/png", "data_b64": _png()}]}))
    res = client.VolumeSandbox(tmp_path, timeout=5).run(GOOD, render_kind="still", fps=24)
    t.join(2)
    assert res.state == "ok" and res.outputs[0].data == client.tiny_png()
    assert [p.name for p in tmp_path.iterdir()] == [".runner"]        # the job folder is gone


def test_a_refusal_in_the_sandbox_comes_back_as_a_failed_run(tmp_path, monkeypatch):
    monkeypatch.setattr(client, "POLL_S", 0.02)
    _beat(tmp_path)
    t = _serve_once(tmp_path, Spawn())
    res = client.VolumeSandbox(tmp_path, timeout=5).run("import socket\n")
    t.join(2)
    assert res.state == "failed" and res.error.startswith("Refused before running:")


def test_the_job_file_is_written_last(tmp_path):
    _beat(tmp_path)
    d = client.VolumeSandbox(tmp_path).submit(GOOD, render_kind="animatic", fps=12)
    assert json.loads((d / "job.json").read_text()) == {"version": 1, "render_kind": "animatic", "fps": 12}
    assert (d / "script.py").read_text() == GOOD and not (d / ".job.json.tmp").exists()
    assert stat.S_IMODE(d.stat().st_mode) & 0o070 == 0o070 and stat.S_IMODE(d.stat().st_mode) & 0o007 == 0


def test_no_heartbeat_means_unavailable(tmp_path):
    with pytest.raises(client.SandboxUnavailable, match="not running"):
        client.VolumeSandbox(tmp_path).run(GOOD)
    _beat(tmp_path, at=time.time() - 3600)
    with pytest.raises(client.SandboxUnavailable, match="not running"):
        client.VolumeSandbox(tmp_path).run(GOOD)
    with pytest.raises(client.SandboxUnavailable, match="does not exist"):
        client.VolumeSandbox(tmp_path / "missing").run(GOOD)


def test_the_worker_gives_up_and_cleans_up_at_its_timeout(tmp_path, monkeypatch):
    monkeypatch.setattr(client, "POLL_S", 0.02)
    _beat(tmp_path)
    with pytest.raises(client.SandboxUnavailable, match="did not answer in time"):
        client.VolumeSandbox(tmp_path, timeout=0.2).run(GOOD)
    assert [p.name for p in tmp_path.iterdir()] == [".runner"]


def test_the_worker_ignores_output_paths_outside_the_job(tmp_path, monkeypatch):
    monkeypatch.setattr(client, "POLL_S", 0.02)
    _beat(tmp_path)
    (tmp_path / "secret").write_text("s")
    sb = client.VolumeSandbox(tmp_path, timeout=5)
    d = sb.submit(GOOD)
    (d / "out").mkdir()
    (d / "out" / "link.png").symlink_to(tmp_path / "secret")
    (d / "out" / "still.png").symlink_to(tmp_path / "secret")
    (d / "result.json").write_text(json.dumps({"state": "ok", "outputs": [
        {"name": "still.png", "content_type": "image/png", "file": "../secret"},
        {"name": "../secret", "content_type": "image/png", "file": "out/link.png"},
        {"name": "animatic.mp4", "content_type": "text/html", "file": "out/link.png"}]}))
    res = sb.wait(d)
    assert res.outputs == []


def test_the_worker_types_outputs_itself(tmp_path):
    _beat(tmp_path)
    sb = client.VolumeSandbox(tmp_path, timeout=5)
    d = sb.submit(GOOD)
    (d / "out").mkdir()
    (d / "out" / "still.png").write_bytes(client.tiny_png())
    (d / "result.json").write_text(json.dumps({"state": "ok", "outputs": [
        {"name": "still.png", "content_type": "text/html", "file": "out/still.png"}]}))
    res = sb.wait(d)
    assert [(o.name, o.content_type) for o in res.outputs] == [("still.png", "image/png")]


def test_the_app_uses_the_jobs_folder_outside_tests(monkeypatch, tmp_path):
    from studio.config import get_settings
    monkeypatch.setattr(type(get_settings()), "is_test", property(lambda self: False))
    monkeypatch.delenv("STUDIO_BLOCKING_JOBS", raising=False)
    with pytest.raises(client.SandboxUnavailable, match="STUDIO_BLOCKING_JOBS"):
        client.get_sandbox()
    monkeypatch.setenv("STUDIO_BLOCKING_JOBS", str(tmp_path))
    assert isinstance(client.get_sandbox(), client.VolumeSandbox)

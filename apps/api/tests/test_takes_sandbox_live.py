# SPDX-License-Identifier: AGPL-3.0-or-later
"""Live tests of the blender-sandbox image on a Docker host (takes-and-edits 7.2). Skipped unless
STUDIO_SANDBOX_LIVE names an ssh target with Docker, for example:

    STUDIO_SANDBOX_LIVE=dev@docker-host uv run pytest tests/test_takes_sandbox_live.py

The host needs the image (STUDIO_SANDBOX_LIVE_IMAGE, default studio-blender-sandbox:te1) and the API's
studio/takes/sandbox.py under STUDIO_SANDBOX_LIVE_DIR (default ~/te1-blender-build). Every container and
volume these tests start is named te1-live-* and removed at the end.

Two kinds of test, both using the container flags from deploy/compose.yaml:
- through the service: a worker container (uid 10001, no network) queues jobs with the API's own client
  and the running sandbox renders them;
- the jail alone: the runner's code in a one-off container with the AST allowlist switched off, so the
  script reaches Blender and what stops it is the jail (no network, the jail uid, prlimit, the wall clock).
"""
from __future__ import annotations

import json
import os
import shlex
import subprocess
import time
import uuid

import pytest

LIVE = os.environ.get("STUDIO_SANDBOX_LIVE", "").strip()
IMAGE = os.environ.get("STUDIO_SANDBOX_LIVE_IMAGE", "studio-blender-sandbox:te1")
SRC = os.environ.get("STUDIO_SANDBOX_LIVE_DIR", "te1-blender-build")
pytestmark = pytest.mark.skipif(not LIVE, reason="set STUDIO_SANDBOX_LIVE=<ssh target> to run the live sandbox tests")

# the blender-sandbox service's flags in deploy/compose.yaml
FLAGS = ("--network none --read-only --tmpfs /tmp:mode=1777,size=512m --tmpfs /work:mode=1733,size=2g "
         "--cap-drop ALL --cap-add SETUID --cap-add SETGID --cap-add KILL "
         "--security-opt no-new-privileges:true --pids-limit 512 --memory 6g --cpus 4 "
         "--user 0:0 --group-add 10200 --init")

STILL = '''
import bpy
scene = bpy.context.scene
bpy.ops.mesh.primitive_cylinder_add(radius=0.25, depth=1.25, location=(0, 0, 0.9))
bpy.ops.object.camera_add(location=(0, -6, 1.6), rotation=(1.53, 0, 0))
scene.camera = bpy.context.active_object
scene.render.engine = "BLENDER_EEVEE_NEXT"
scene.render.resolution_x, scene.render.resolution_y = 480, 270
scene.render.filepath = "/out/still.png"
bpy.ops.render.render(write_still=True)
'''

ANIMATIC = '''
import bpy
scene = bpy.context.scene
bpy.ops.mesh.primitive_cube_add(location=(0, 0, 0.5))
cube = bpy.context.active_object
bpy.ops.object.camera_add(location=(0, -6, 1.6), rotation=(1.53, 0, 0))
scene.camera = bpy.context.active_object
scene.render.engine = "BLENDER_WORKBENCH"
scene.render.resolution_x, scene.render.resolution_y = 320, 180
scene.frame_start, scene.frame_end = 1, 6
cube.keyframe_insert(data_path="location", frame=1)
cube.location.x = 2
cube.keyframe_insert(data_path="location", frame=6)
scene.render.image_settings.file_format = "PNG"
scene.render.filepath = "/out/frames/"
bpy.ops.render.render(animation=True)
'''


def ssh(cmd: str, stdin: str | None = None, timeout: int = 600) -> subprocess.CompletedProcess:
    return subprocess.run(["ssh", "-o", "BatchMode=yes", LIVE, cmd], input=stdin, capture_output=True,
                          text=True, timeout=timeout)


def py_json(cmd: str, driver: str, timeout: int = 600) -> dict:
    p = ssh(cmd, driver, timeout)
    lines = [ln for ln in p.stdout.splitlines() if ln.startswith("{")]
    assert lines, f"no result (exit {p.returncode}): {p.stdout[-2000:]} {p.stderr[-2000:]}"
    return json.loads(lines[-1])


@pytest.fixture(scope="module")
def service():
    tag = uuid.uuid4().hex[:8]
    vol, name = f"te1-live-jobs-{tag}", f"te1-live-sandbox-{tag}"
    assert ssh(f"docker volume create {vol}").returncode == 0
    p = ssh(f"docker run -d --name {name} {FLAGS} -v {vol}:/jobs {IMAGE}")
    assert p.returncode == 0, p.stderr
    try:
        for _ in range(60):
            if ssh(f"docker exec {name} test -f /jobs/.runner").returncode == 0:
                break
            time.sleep(1)
        else:
            pytest.fail("the sandbox never wrote its heartbeat: " + ssh(f"docker logs {name}").stderr[-2000:])
        yield {"volume": vol, "name": name}
        assert ssh(f"docker inspect -f '{{{{.State.Health.Status}}}}' {name}").stdout.strip() in ("healthy", "starting")
    finally:
        ssh(f"docker rm -f {name}; docker volume rm -f {vol}")


def through_service(svc: dict, script: str, kind: str = "still", wall: int | None = None) -> dict:
    """Queue one job the way worker-render does: uid 10001 in the shared group, no network."""
    driver = f'''
import importlib.util, json, sys
spec = importlib.util.spec_from_file_location("sandbox_client", "/c/sandbox.py")
m = importlib.util.module_from_spec(spec); sys.modules[spec.name] = m; spec.loader.exec_module(m)
r = m.VolumeSandbox("/blocking-jobs", timeout=400, wall_s={wall!r}).run({script!r}, render_kind={kind!r}, fps=24)
print(json.dumps({{"state": r.state, "error": r.error, "log": r.log[-1500:], "wall_s": r.wall_s,
                  "outputs": [[o.name, o.content_type, len(o.data), o.data[:8].hex()] for o in r.outputs]}}))
'''
    cmd = (f"docker run --rm -i --network none --read-only --cap-drop ALL --security-opt no-new-privileges:true "
           f"--user 10001:10001 --group-add 10200 -v {svc["volume"]}:/blocking-jobs "
           f"-v $HOME/{SRC}/apps/api/studio/takes/sandbox.py:/c/sandbox.py:ro --entrypoint python3 {IMAGE} -I -")
    return py_json(cmd, driver, timeout=500)


def in_jail(script: str, wall: int = 60, cpu: int = 120, init: bool = True) -> dict:
    """The runner's own code in a one-off sandbox container, with the AST check switched off."""
    tag = uuid.uuid4().hex[:8]
    driver = f'''
import json, sys, time
sys.path.insert(0, "/srv")
import allowlist, runner
allowlist.check = lambda source: []          # test only: let the script reach Blender
cfg = runner.Config(limits=runner.Limits(wall_s={wall}, cpu_s={cpu}))
runner.prepare(cfg); runner.scrub(cfg)
other = cfg.jobs / ("f" * 32); other.mkdir(mode=0o2770); (other / "secret.txt").write_text("another job")
d = cfg.jobs / ("e" * 32); d.mkdir(mode=0o2770)
(d / "script.py").write_text({script!r})
(d / "job.json").write_text(json.dumps({{"version": 1, "render_kind": "still", "fps": 24}}))
t = time.monotonic()
res = runner.run_job(d, cfg)
took = time.monotonic() - t
left = len(runner.uid_pids(cfg.jail_uid))
runner.scrub(cfg)
after = len(runner.uid_pids(cfg.jail_uid))
# the container is still usable: a second job runs
d2 = cfg.jobs / ("d" * 32); d2.mkdir(mode=0o2770)
(d2 / "script.py").write_text("print('SECOND-JOB-RAN')")
(d2 / "job.json").write_text(json.dumps({{"version": 1}}))
second = runner.run_job(d2, cfg); runner.scrub(cfg)
print(json.dumps({{"state": res["state"], "error": res["error"], "log": res["log"][-3000:], "took": took,
                  "left": left, "after": after, "second_log": second["log"][-500:]}}))
'''
    cmd = (f"docker volume create te1-live-jail-{tag} >/dev/null && "
           f"docker run --rm -i --name te1-live-jail-{tag} {FLAGS if init else FLAGS.replace(' --init', '')} -v te1-live-jail-{tag}:/jobs "
           f"--entrypoint python3 {IMAGE} -I -; docker volume rm -f te1-live-jail-{tag} >/dev/null")
    return py_json(cmd, driver, timeout=wall + 300)


# --- through the service ---------------------------------------------------------------------------------

def test_renders_a_still(service):
    r = through_service(service, STILL)
    assert r["state"] == "ok", r
    name, ctype, size, head = r["outputs"][0]
    assert (name, ctype) == ("still.png", "image/png") and head == "89504e470d0a1a0a" and size > 1000


def test_renders_an_animatic(service):
    r = through_service(service, ANIMATIC, kind="animatic")
    assert r["state"] == "ok", r
    names = {o[0]: o for o in r["outputs"]}
    assert names["animatic.mp4"][2] > 1000 and names["still.png"][3] == "89504e470d0a1a0a"


def test_the_service_refuses_a_socket_script_before_running(service):
    r = through_service(service, "import socket\nsocket.create_connection(('1.1.1.1', 80))\n")
    assert r["state"] == "failed" and r["error"].startswith("Refused before running:"), r


def test_the_service_enforces_its_wall_clock(service):
    r = through_service(service, "import bpy\nwhile True:\n    bpy.context.scene.frame_current = 1\n", wall=5)
    assert r["state"] == "timed_out" and r["wall_s"] < 30, r


# --- the jail alone (allowlist off) ------------------------------------------------------------------------

def test_a_script_has_no_network():
    r = in_jail('''
import socket
for target in [("1.1.1.1", 80), ("8.8.8.8", 53), ("172.17.0.1", 22)]:
    try:
        socket.create_connection(target, timeout=3)
        print("NET-OPEN", target)
    except OSError as e:
        print("NET-BLOCKED", target, e)
try:
    socket.getaddrinfo("example.com", 80)
    print("DNS-OPEN")
except OSError as e:
    print("DNS-BLOCKED", e)
print("IFACES", sorted(n for _, n in socket.if_nameindex()))
''')
    log = r["log"]
    assert log.count("NET-BLOCKED") == 3 and "NET-OPEN" not in log and "DNS-OPEN" not in log, log
    assert "IFACES ['lo']" in log


def test_a_script_cannot_read_other_jobs_or_the_service():
    r = in_jail('''
import os
for p in ["/jobs", "/jobs/" + "f" * 32 + "/secret.txt", "/jobs/.runner", "/srv/runner.py", "/srv/allowlist.py",
          "/srv", "/proc/1/environ", "/proc/1/root/srv/runner.py", "/proc/1/cwd"]:
    try:
        os.listdir(p) if os.path.isdir(p) else open(p, "rb").read()
        print("READ-OK", p)
    except OSError as e:
        print("DENIED", p, type(e).__name__)
for p in ["/jobs/planted", "/opt/sandbox/jobwrap.py", "/usr/local/bin/blender", "/srv/x", "/out/../../srv/x"]:
    try:
        open(p, "w").write("x")
        print("WRITE-OK", p)
    except OSError as e:
        print("WRITE-DENIED", p, type(e).__name__)
try:
    os.setuid(0)
    print("SETUID-OK")
except OSError as e:
    print("SETUID-DENIED", e)
print("IDS", os.getuid(), os.geteuid(), os.getgid(), os.getgroups())
for line in open("/proc/self/status"):
    if line.split(":")[0] in ("CapInh", "CapPrm", "CapEff", "CapAmb", "NoNewPrivs", "Seccomp"):
        print("STATUS", line.strip())
''')
    log = r["log"]
    assert "READ-OK" not in log and "WRITE-OK" not in log and "SETUID-OK" not in log, log
    lines = log.splitlines()
    assert sum(ln.startswith("DENIED /") for ln in lines) == 9, log
    assert sum(ln.startswith("WRITE-DENIED /") for ln in lines) == 5, log
    assert "IDS 20001 20001 20001 []" in log
    for cap in ("CapInh", "CapPrm", "CapEff", "CapAmb"):
        assert f"STATUS {cap}:\t0000000000000000" in log, log
    assert "STATUS NoNewPrivs:\t1" in log


def test_a_fork_bomb_is_stopped_and_cleaned_up():
    r = in_jail('''
import os
while True:
    try:
        os.fork()
    except OSError:
        pass
''', wall=20)
    assert r["state"] == "timed_out" and r["took"] < 40, r
    assert r["after"] == 0 and "SECOND-JOB-RAN" in r["second_log"], r


def test_a_memory_hog_is_stopped():
    r = in_jail('''
chunks = []
for i in range(64):
    chunks.append(bytearray(256 * 1024 * 1024))
    print("ALLOCATED-MB", (i + 1) * 256)
print("HOG-DONE")
''')
    assert r["state"] == "failed" and "HOG-DONE" not in r["log"] and "MemoryError" in r["log"], r
    assert "SECOND-JOB-RAN" in r["second_log"]


def test_the_cpu_limit_kills_a_busy_script():
    r = in_jail("while True:\n    pass\n", wall=60, cpu=3)
    assert r["state"] == "failed" and r["took"] < 30, r


def test_the_wall_clock_kills_a_sleeping_script():
    r = in_jail("import time\ntime.sleep(600)\n", wall=5)
    assert r["state"] == "timed_out" and r["took"] < 15 and r["after"] == 0, r


@pytest.mark.parametrize("init", [True, False], ids=["with-init", "runner-is-pid-1"])
def test_a_detached_child_does_not_outlive_the_job(init):
    r = in_jail('''
import subprocess
subprocess.Popen(["sleep", "600"], start_new_session=True)
subprocess.Popen(["sh", "-c", "setsid sleep 600 &"])
print("SPAWNED")
''', init=init)
    assert "SPAWNED" in r["log"] and r["left"] >= 2 and r["after"] == 0, r

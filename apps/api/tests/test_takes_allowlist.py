# SPDX-License-Identifier: AGPL-3.0-or-later
"""Static check of Blender blocking scripts (takes-and-edits 7.1): deny by default, one test per escape."""
import pytest

from studio.takes.allowlist import ScriptRefused, check, ensure_allowed

VALID = '''
import bpy
import math
import random
from mathutils import Vector, Euler

bpy.ops.wm  # placeholder removed below
'''.replace("bpy.ops.wm  # placeholder removed below\n", "")

VALID += '''
scene = bpy.context.scene
for ob in list(bpy.data.objects):
    bpy.data.objects.remove(ob, do_unlink=True)

def capsule(name, x, y, height=1.75):
    bpy.ops.mesh.primitive_cylinder_add(radius=0.25, depth=height - 0.5, location=(x, y, height / 2))
    body = bpy.context.active_object
    body.name = name
    return body

mara = capsule("Mara", 0.0, 0.0)
coll = bpy.data.collections.new("Props")
scene.collection.children.link(coll)
bpy.ops.object.camera_add(location=Vector((0, -6, 1.6)), rotation=Euler((math.radians(88), 0, 0)))
cam = bpy.context.active_object
cam.data.lens = 35
scene.camera = cam
scene.render.engine = "BLENDER_EEVEE_NEXT"
scene.render.resolution_x, scene.render.resolution_y = 960, 540
scene.render.fps = 24
scene.frame_end = round(3.0 * 24)
cam.keyframe_insert(data_path="location", frame=1)
cam.location.x += random.uniform(-0.1, 0.1)
cam.keyframe_insert(data_path="location", frame=scene.frame_end)
points = [Vector((i, 0, 0)) @ cam.matrix_world.to_3x3() for i in range(3)]
heights = {o.name: o.dimensions.z for o in bpy.data.objects if o.type == "MESH"}
scene.render.filepath = "/out/still.png"
try:
    bpy.ops.render.render(write_still=True)
except RuntimeError as err:
    print(f"render failed: {err}")
'''


def first(src):
    """The refusal, with every problem's message (the exception's text names the first)."""
    with pytest.raises(ScriptRefused) as e:
        ensure_allowed(src)
    assert str(e.value) == str(e.value.problems[0])
    return " | ".join(str(p) for p in e.value.problems)


def test_a_normal_blocking_script_passes():
    assert check(VALID) == []
    ensure_allowed(VALID)


def test_forbidden_socket_import_is_named():
    msg = first("import bpy\nimport socket\n")
    assert msg.startswith("import of socket is not allowed") and "(line 2)" in msg


@pytest.mark.parametrize("src,needle", [
    ("import os", "import of os"),
    ("import subprocess", "import of subprocess"),
    ("import socket as s", "import of socket"),
    ("from subprocess import run", "import of subprocess"),
    ("from socket import socket", "import of socket"),
    ("import sys", "import of sys"),
    ("import importlib", "import of importlib"),
    ("import ctypes", "import of ctypes"),
    ("import urllib.request", "import of urllib.request"),
    ("import bpy, os", "import of os"),
    ("from . import thing", "relative imports"),
    ("from math import *", "import * from math"),
    ("import bpy.utils", "import of bpy.utils"),
    ("from bpy import utils", "import of bpy.utils"),
    ("from bpy import app\napp.driver_namespace['x'] = 1", "app.driver_namespace"),
])
def test_import_escapes(src, needle):
    assert needle in first(src)


@pytest.mark.parametrize("src,needle", [
    ("__import__('os').system('id')", "__import__ is not allowed"),
    ("exec('import os')", "exec is not allowed"),
    ("eval('1+1')", "eval is not allowed"),
    ("compile('x', 'f', 'exec')", "compile is not allowed"),
    ("open('/etc/passwd').read()", "open is not allowed"),
    ("f = open\n", "open is not allowed"),
    ("getattr(1, 'real')", "getattr is not allowed"),
    ("setattr(1, 'x', 2)", "setattr is not allowed"),
    ("globals()", "globals is not allowed"),
    ("locals()", "locals is not allowed"),
    ("vars()", "vars is not allowed"),
    ("breakpoint()", "breakpoint is not allowed"),
    ("type('X', (), {})", "type is not allowed"),
    ("object()", "object is not allowed"),
    ("__builtins__", "__builtins__ is not allowed"),
    ("print(__name__)", "__name__ is not allowed"),
    ("input()", "input is not allowed"),
    ("exit()", "exit is not allowed"),
    ("os.system('id')", "os is not defined"),
    ("socket.socket()", "socket is not defined"),
])
def test_name_escapes(src, needle):
    assert needle in first(src)


@pytest.mark.parametrize("src,needle", [
    ("().__class__.__bases__[0].__subclasses__()", "attribute __class__"),
    ("x = 1\nx.__class__", "attribute __class__"),
    ("def f(): pass\nf.__globals__", "attribute __globals__"),
    ("(lambda: 0).__code__", "attribute __code__"),
    ("import bpy\nbpy._private", "attribute _private"),
    ("x = {}\nx['__builtins__']", "'__builtins__'"),
    ("'{0.__class__}'.format(1)", "'__class__'"),
    ("x = 1\nf'{x.__class__}'", "attribute __class__"),
    ("import random\nrandom.__dict__", "attribute __dict__"),
])
def test_dunder_escapes(src, needle):
    assert needle in first(src)


@pytest.mark.parametrize("src,needle", [
    ("import bpy\nbpy.ops.wm.url_open(url='http://example.com')", "bpy.ops.wm"),
    ("import bpy\nbpy.ops.wm.save_as_mainfile(filepath='/tmp/x.blend')", "bpy.ops.wm"),
    ("import bpy\nbpy.utils.execfile('/tmp/x.py')", "bpy.utils"),
    ("import bpy\nt = bpy.data.texts.new('x')", "bpy.data.texts"),
    ("import bpy\nbpy.ops.script.python_file_run(filepath='/tmp/x.py')", "bpy.ops.script"),
    ("import bpy\nbpy.ops.text.run_script()", "bpy.ops.text"),
    ("import bpy\nbpy.app.handlers.frame_change_pre.append(print)", "bpy.app.handlers"),
    ("import bpy\nbpy.app.driver_namespace['os'] = 1", "bpy.app.driver_namespace"),
    ("import bpy\nbpy.data.libraries.load('/tmp/x.blend')", "bpy.data.libraries"),
    ("import bpy\nbpy.context.preferences.filepaths", "bpy.context.preferences"),
    ("import bpy\nbpy.ops.import_scene.gltf(filepath='/x')", "bpy.ops.import_scene"),
    ("import bpy\nd = bpy.context.object.driver_add('location')", "driver_add"),
    ("import bpy\nbpy.ops.preferences.addon_install(filepath='/x.zip')", "bpy.ops.preferences"),
])
def test_bpy_code_and_file_escapes(src, needle):
    assert needle in first(src)


@pytest.mark.parametrize("src,needle", [
    ("class X:\n    pass", "class definitions are not allowed"),
    ("def g():\n    yield 1", "generators (yield) are not allowed"),
    ("async def g():\n    pass", "async functions are not allowed"),
    ("x = 1\ndef g():\n    global x\n    x = 2", "global are not allowed"),
    ("def deco(f):\n    return f\n@deco\ndef g():\n    pass", "decorators are not allowed"),
    ("x = (i for i in range(3))", "generator expressions are not allowed"),
    ("match 1:\n    case 1:\n        pass", "match statements are not allowed"),
    ("def __init__():\n    pass", "function name __init__"),
    ("def f(__x):\n    return 1", "argument name __x"),
    ("import bpy\ndef (:", "does not parse"),
    ("x = 'a' * 70000", None),
])
def test_syntax_escapes(src, needle):
    if needle is None:   # big but valid source still passes; only the source size is limited
        assert check(src) == []
        assert check("# " + "x" * (65 * 1024))[0].rule == "size"
        return
    assert needle in first(src)


def test_every_problem_is_listed_in_line_order():
    problems = check("import os\nimport bpy\neval('1')\nbpy.utils.x()\n")
    assert [(p.line, p.rule) for p in problems] == [(1, "import"), (3, "name"), (4, "attribute")]

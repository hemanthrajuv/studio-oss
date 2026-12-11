# SPDX-License-Identifier: AGPL-3.0-or-later
"""edit-and-delivery 1.1: ffmpeg 7 is available and the lavfi fixture makes a 3-second 24 fps clip asset."""
import re
import subprocess
import uuid

from editfixtures import lavfi, needs_ffmpeg  # noqa: F401 - fixture
from studio.db import tenant_session
from studio.db.models import Asset
from studio.media.store import get_store
from studio.takes import ops


@needs_ffmpeg
def test_ffmpeg_is_version_7_or_later():
    out = subprocess.run([ops.ffmpeg_bin(), "-version"], capture_output=True, check=True).stdout.decode()
    major = int(re.match(r"ffmpeg version n?(\d+)", out).group(1))
    assert major >= 7, out.splitlines()[0]


def test_opentimelineio_is_installed():
    import opentimelineio as otio
    assert otio.opentime.RationalTime(24, 24).to_seconds() == 1.0


@needs_ffmpeg
def test_lavfi_fixture_makes_a_3_second_24fps_clip(person, lavfi, tmp_path):  # noqa: F811
    project = person.project()
    asset_id = lavfi(project["id"])
    with tenant_session(person.company_id) as db:
        a = db.get(Asset, uuid.UUID(asset_id))
        assert a.content_type == "video/mp4"
        p = tmp_path / "c.mp4"
        p.write_bytes(get_store().get(a.key))
    info = ops.probe(p)
    assert (info.fps, info.frames, info.duration_s) == (24.0, 72, 3.0)
    streams = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type", "-of", "csv=p=0",
                              str(p)], capture_output=True, check=True).stdout.decode().split()
    assert sorted(streams) == ["audio", "video"]

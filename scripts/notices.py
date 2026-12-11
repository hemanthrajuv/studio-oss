#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Third-party notices and the licence allowlist check.

    python3 scripts/notices.py              # write THIRD_PARTY_NOTICES.md
    python3 scripts/notices.py --check      # exit 1 if a licence is not allowed or the file is stale
    python3 scripts/notices.py record-ffmpeg --image studio-api:TAG   # refresh deploy/ffmpeg-build.txt

What it lists:
  - the API's runtime Python packages (`uv export --no-dev --extra s3`, Linux markers), licences read from
    the installed metadata, or from RECORDED for packages not installed here (the s3 extra)
  - the web server's production packages (`pnpm licenses list --prod`, platform builds folded together)
  - ffmpeg as shipped in the API image (deploy/ffmpeg-build.txt, recorded from the image's `ffmpeg -version`)
  - OpenTimelineIO (Apache-2.0), the Blender sandbox image's Blender, and HyperFrames noted as not shipped
  - every installed provider plugin's declared licence (entry point `studio.providers`)
  - sample media with licence and source (media-licences.yaml)

Every licence must be on ALLOWED (an SPDX expression passes when one side of each OR and every part of
an AND is allowed). Copyleft licences allowed only for separate programs (GPL) are accepted only for
components marked `separate`. Run it with the API's environment so the package metadata is there:
`cd apps/api && uv run python ../../scripts/notices.py --check`.
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
OUT = ROOT / "THIRD_PARTY_NOTICES.md"
FFMPEG_FILE = ROOT / "deploy" / "ffmpeg-build.txt"

ALLOWED = {
    "MIT", "MIT-0", "MIT-CMU", "BSD-2-Clause", "BSD-3-Clause", "0BSD", "Apache-2.0", "ISC", "MPL-2.0",
    "LGPL-2.1-or-later", "LGPL-2.1-only", "LGPL-3.0-or-later", "LGPL-3.0-only", "AGPL-3.0-or-later",
    "AGPL-3.0-only", "PSF-2.0", "Python-2.0", "CC0-1.0", "CC-BY-4.0", "Zlib", "Unlicense", "BlueOak-1.0.0",
    "Apache-2.0 WITH LLVM-exception",
}
SEPARATE_ONLY = {"GPL-2.0-or-later", "GPL-2.0-only", "GPL-3.0-or-later", "GPL-3.0-only"}

# Free-text licence fields and classifiers seen in package metadata, mapped to SPDX ids.
ALIASES = {
    "mit": "MIT", "mit license": "MIT", "the mit license": "MIT", "expat": "MIT",
    "bsd": "BSD-3-Clause", "bsd license": "BSD-3-Clause", "new bsd": "BSD-3-Clause", "bsd-3": "BSD-3-Clause",
    "bsd 3-clause license": "BSD-3-Clause", "3-clause bsd license": "BSD-3-Clause",
    "2-clause bsd license": "BSD-2-Clause", "bsd 2-clause license": "BSD-2-Clause",
    "apache 2.0": "Apache-2.0", "apache 2.0 license": "Apache-2.0", "apache license 2.0": "Apache-2.0",
    "apache license, version 2.0": "Apache-2.0", "apache software license": "Apache-2.0", "apache-2": "Apache-2.0",
    "isc license (iscl)": "ISC", "isc license": "ISC",
    "mozilla public license 2.0 (mpl 2.0)": "MPL-2.0", "python software foundation license": "PSF-2.0",
}
# Packages whose metadata is free text we checked by hand, or that are not installed in this environment
# (the s3 extra the image adds). Each was read from the package's own licence file on PyPI.
RECORDED = {
    "boto3": "Apache-2.0", "botocore": "Apache-2.0", "s3transfer": "Apache-2.0", "jmespath": "MIT",
    "six": "MIT", "python-dateutil": "Apache-2.0 OR BSD-3-Clause", "urllib3": "MIT",
    "scipy": "BSD-3-Clause", "numba": "BSD-2-Clause",
}
PLATFORM = re.compile(r"-(darwin|linux|linuxmusl|win32|freebsd)-(arm64|x64|ia32|arm)(-(gnu|musl|msvc))?$")


@dataclasses.dataclass(frozen=True)
class Component:
    group: str
    name: str
    version: str
    licence: str
    note: str = ""
    separate: bool = False  # a separate program (only executed), so GPL is fine


# ---------------------------------------------------------------------------------------------- licences
def normalise(text: str | None) -> str | None:
    if not text:
        return None
    t = " ".join(text.split())
    if t in ALLOWED or t in SEPARATE_ONLY or re.fullmatch(r"[A-Za-z0-9.+\-() ]+", t) and (" OR " in t or " AND " in t):
        return t
    return ALIASES.get(t.lower())


def allowed(expr: str, separate: bool = False) -> bool:
    ok = ALLOWED | (SEPARATE_ONLY if separate else set())
    expr = expr.strip()
    if expr.startswith("(") and expr.endswith(")"):
        expr = expr[1:-1]
    if " OR " in expr:
        return any(allowed(p, separate) for p in expr.split(" OR "))
    if " AND " in expr:
        return all(allowed(p, separate) for p in expr.split(" AND "))
    return expr.strip("() ") in ok


def problems(components: list[Component]) -> list[str]:
    out = []
    for c in components:
        if not c.licence or c.licence == "UNKNOWN":
            out.append(f"{c.group}: {c.name} {c.version}: licence unknown")
        elif not allowed(c.licence, c.separate):
            why = " (allowed only for separate programs)" if any(s in c.licence for s in SEPARATE_ONLY) else ""
            out.append(f"{c.group}: {c.name} {c.version}: licence {c.licence} is not on the allowed list{why}")
    return out


# ---------------------------------------------------------------------------------------------- sources
def python_components() -> list[Component]:
    import importlib.metadata as md
    req = subprocess.run(["uv", "export", "--no-dev", "--extra", "s3", "--format", "requirements-txt",
                          "--no-hashes", "--no-emit-project", "--frozen"], cwd=ROOT / "apps" / "api",
                         check=True, capture_output=True, text=True).stdout
    out = []
    for line in req.splitlines():
        if not line or not line[0].isalnum():
            continue
        spec, _, marker = line.partition(";")
        if "win32" in marker and "!=" not in marker or "emscripten" in marker and "==" in marker:
            continue  # not installed on the Linux image
        name, _, version = spec.strip().partition("==")
        if name in RECORDED:
            out.append(Component("Python (API)", name, version, RECORDED[name]))
            continue
        try:
            meta = md.metadata(name)
        except md.PackageNotFoundError:
            out.append(Component("Python (API)", name, version, "UNKNOWN", "not installed here and not recorded"))
            continue
        lic = normalise(meta.get("License-Expression")) or normalise(meta.get("License"))
        if not lic:
            classifiers = [c.split("::")[-1].strip() for c in meta.get_all("Classifier") or []
                           if c.startswith("License ::")]
            ids = [normalise(c) for c in classifiers]
            lic = " OR ".join(sorted({i for i in ids if i})) or None
        out.append(Component("Python (API)", name, version, lic or "UNKNOWN"))
    return out


def web_components() -> list[Component]:
    web = ROOT / "apps" / "web"
    if not (web / "node_modules").exists():
        raise SystemExit("apps/web/node_modules is missing: run `pnpm install --frozen-lockfile` in apps/web first")
    data = json.loads(subprocess.run(["pnpm", "licenses", "list", "--prod", "--json"], cwd=web, check=True,
                                     capture_output=True, text=True).stdout)
    seen: dict[str, Component] = {}
    for lic, pkgs in data.items():
        for p in pkgs:
            name = PLATFORM.sub("-<platform>", p["name"])
            versions = p.get("versions") or [p.get("version", "")]
            if name != p["name"]:
                versions = ["per platform"]
            seen[name] = Component("Web server (Node)", name, ", ".join(versions), normalise(lic) or lic)
    return list(seen.values())


def ffmpeg_component() -> Component:
    if not FFMPEG_FILE.exists():
        return Component("Programs in the images", "ffmpeg", "?", "UNKNOWN", "run record-ffmpeg", True)
    text = FFMPEG_FILE.read_text()
    version = re.search(r"ffmpeg version (\S+)", text)
    flags = set(re.findall(r"--enable-[a-z0-9-]+", text))
    if "--enable-nonfree" in flags:
        lic = "UNKNOWN"  # a nonfree build cannot be redistributed
    elif "--enable-gpl" in flags:
        lic = "GPL-3.0-or-later" if "--enable-version3" in flags else "GPL-2.0-or-later"
    else:
        lic = "LGPL-3.0-or-later" if "--enable-version3" in flags else "LGPL-2.1-or-later"
    return Component("Programs in the images", "ffmpeg", version.group(1) if version else "?", lic,
                     "Debian's build in the API image, run as a separate program; configure flags in "
                     "deploy/ffmpeg-build.txt. An LGPL-only build can replace it (docs/self-hosting).", True)


def _blender_version() -> str:
    m = re.search(r"ARG BLENDER_VERSION=(\S+)", (ROOT / "apps" / "blender-sandbox" / "Dockerfile").read_text())
    return m.group(1) if m else "?"


def fixed_components() -> list[Component]:
    return [
        Component("Programs in the images", "Blender", _blender_version(), "GPL-3.0-or-later",
                  "official Linux build from download.blender.org, in the studio-blender-sandbox image only, "
                  "run as a separate program", True),
        Component("Not shipped", "HyperFrames", "-", "Apache-2.0",
                  "referenced in research notes; not bundled, not installed, not called"),
    ]


def plugin_components() -> list[Component]:
    import importlib.metadata as md
    out = []
    for ep in md.entry_points(group="studio.providers"):
        dist = getattr(ep, "dist", None)
        if dist is None or dist.metadata["Name"] == "studio":
            continue
        meta = dist.metadata
        lic = normalise(meta.get("License-Expression")) or normalise(meta.get("License")) or "UNKNOWN"
        out.append(Component("Provider plugins", f"{meta['Name']} ({ep.name})", dist.version, lic))
    return out


def media_components() -> list[Component]:
    sys.path.insert(0, str(ROOT / "scripts"))
    from check_private import load_media_licences  # noqa: E402
    return [Component("Sample media", path, "-", e.get("licence", "UNKNOWN"), e.get("source", ""))
            for path, e in sorted(load_media_licences(ROOT).items())]


def collect() -> list[Component]:
    return [*python_components(), *web_components(), ffmpeg_component(), *fixed_components(),
            *plugin_components(), *media_components()]


# ---------------------------------------------------------------------------------------------- output
GROUP_ORDER = ["Programs in the images", "Python (API)", "Web server (Node)", "Provider plugins", "Sample media",
               "Not shipped"]


def render(components: list[Component]) -> str:
    lines = [
        "<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->",
        "# Third-party notices",
        "",
        "Generated by `scripts/notices.py`; do not edit by hand. Continuous integration regenerates this file",
        "and fails when it differs or when a licence is not on the allowed list (see CONTRIBUTING.md).",
        "",
        "Studio's own code is AGPL-3.0-or-later (`LICENSE`); content packs are CC-BY-4.0 (`packs/LICENSE`);",
        "the plugin SDK is MIT and the plugin template MIT-0. The components below keep their own licences.",
        "",
    ]
    for group in GROUP_ORDER:
        rows = sorted((c for c in components if c.group == group), key=lambda c: c.name.lower())
        if not rows:
            continue
        lines += [f"## {group}", "", "| Component | Version | Licence | Note |", "|---|---|---|---|"]
        lines += [f"| {c.name} | {c.version} | {c.licence} | {c.note} |" for c in rows]
        lines.append("")
    return "\n".join(lines)


def record_ffmpeg(image: str) -> int:
    out = subprocess.run(["docker", "run", "--rm", "--entrypoint", "ffmpeg", image, "-hide_banner", "-version"],
                         check=True, capture_output=True, text=True).stdout.splitlines()
    pkg = subprocess.run(["docker", "run", "--rm", "--entrypoint", "dpkg-query", image, "-W",
                          "-f=${Package} ${Version}\n", "ffmpeg"], capture_output=True, text=True).stdout.strip()
    FFMPEG_FILE.write_text("# SPDX-License-Identifier: AGPL-3.0-or-later\n"
                           f"# `ffmpeg -version` in the API image; Debian package: {pkg}\n"
                           + "\n".join(out[:3]) + "\n")
    print(f"wrote {FFMPEG_FILE.relative_to(ROOT)}")
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["record-ffmpeg"]:
        ap = argparse.ArgumentParser(prog="notices.py record-ffmpeg")
        ap.add_argument("--image", required=True)
        return record_ffmpeg(ap.parse_args(argv[1:]).image)
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--check", action="store_true", help="fail on a disallowed licence or a stale file")
    args = ap.parse_args(argv)
    components = collect()
    bad = problems(components)
    text = render(components)
    for b in bad:
        print(b)
    if args.check:
        stale = not OUT.exists() or OUT.read_text() != text
        if stale:
            print("THIRD_PARTY_NOTICES.md is out of date: run `python3 scripts/notices.py` (in the API env) and commit it")
        if bad or stale:
            return 1
        print(f"notices ok ({len(components)} components)")
        return 0
    OUT.write_text(text)
    print(f"wrote {OUT.relative_to(ROOT)} ({len(components)} components)")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())

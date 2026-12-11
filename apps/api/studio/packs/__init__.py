# SPDX-License-Identifier: AGPL-3.0-or-later
"""Content packs: the file format, its validator, declarative pack tests and the craft-index rows.

    python -m studio.packs test  [path]   validate every pack and run its tests (exit 1 on any failure)
    python -m studio.packs index [path]   print the craft index rows built from the pack files, as JSON
    python -m studio.packs audit [path]   licence and source check over the raw files

`path` is a packs folder (each sub-folder a pack) or one pack folder; default: the repo's `packs/`
(or STUDIO_PACKS_ROOT). Nothing here touches the database; the loader (learning-loop 2.3) writes the rows
`index.build()` returns. See packs/README.md for the format.
"""
from studio.packs.checks import RULES, run, run_pack
from studio.packs.index import build as build_index
from studio.packs.schema import KIND_MODELS, KINDS, Manifest, Source
from studio.packs.validator import Issue, PackReport, pack_dirs, validate_all, validate_pack

__all__ = ["KINDS", "KIND_MODELS", "RULES", "Issue", "Manifest", "PackReport", "Source", "build_index",
           "pack_dirs", "run", "run_pack", "validate_all", "validate_pack"]

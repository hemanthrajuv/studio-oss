# SPDX-License-Identifier: AGPL-3.0-or-later
"""The shipped library: prompts, prompt versions, rubrics, rubric versions and eval cases that ship with
Studio, kept in `library/library.sqlite` (with its text twin `library/library.sql`) and reviewed in git.

The app reads the file read-only (`loader.current()`); Postgres holds tenant state only. Maintainers use

    python -m studio.library build             rebuild library.sqlite from library.sql
    python -m studio.library dump              rewrite library.sql from library.sqlite
    python -m studio.library check [--base R]  drift, dirty file, append-only, pack drift, missing keys
    python -m studio.library import-packs [packs/]
    python -m studio.library import-defaults
    python -m studio.library publish <prompt> <version> --company <slug> [--live]

See library/README.md.
"""
from studio.library.loader import (EvalCase, EvalSet, Library, LibraryKeyMissing, Prompt, PromptVersion, Rubric,
                                   RubricVersion, clear_cache, current, default_path, load)

__all__ = ["EvalCase", "EvalSet", "Library", "LibraryKeyMissing", "Prompt", "PromptVersion", "Rubric",
           "RubricVersion", "clear_cache", "current", "default_path", "load"]

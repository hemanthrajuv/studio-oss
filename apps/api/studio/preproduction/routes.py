# SPDX-License-Identifier: AGPL-3.0-or-later
"""All pre-production and reference routers, included once by studio.main."""
from __future__ import annotations

from fastapi import APIRouter


def routers() -> list[APIRouter]:
    from studio.preproduction import registrations  # noqa: F401  (permission, item types, links)
    from studio.preproduction import cards, library, shotlist, shots
    from studio.preproduction.breakdown import gate  # noqa: F401  (Gate C registrations)
    from studio.preproduction.breakdown import routes as breakdown
    from studio.preproduction.beatgrid import routes as beatgrid
    from studio.references import gate as ref_gate  # noqa: F401  (Gate D registrations)
    from studio.references import registrations as ref_registrations  # noqa: F401
    from studio.references import routes as references
    return [breakdown.router, cards.router, library.router, shots.router, shotlist.router, beatgrid.router, references.router]

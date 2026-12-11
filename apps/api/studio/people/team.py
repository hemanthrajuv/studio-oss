# SPDX-License-Identifier: AGPL-3.0-or-later
"""Solo and team mode. A workspace is in team mode when it has more than one member or any pending
invitation; team-only screens are gated on it. The API's behaviour does not change by mode."""
from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session as DB

from studio.db.models import Membership


def team_mode(db: DB, org_id: uuid.UUID) -> bool:
    from studio.people.invitations import pending_count  # invitations imports mail; keep start-up light

    members = db.scalar(select(func.count()).select_from(Membership).where(Membership.org_id == org_id)) or 0
    return members > 1 or pending_count(db, org_id) > 0

# SPDX-License-Identifier: AGPL-3.0-or-later
"""Companies, organisations and memberships."""
from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session as DB

from studio.db import set_company
from studio.db.models import Company, Membership, Organisation, User
from studio.deps import user_companies


def create_workspace(db: DB, user: User, company_name: str, org_name: str = "Personal",
                     ) -> tuple[Company, Organisation]:
    """A company with one organisation owned by `user`. Leaves the new company set."""
    company_id = uuid.uuid4()
    set_company(db, company_id)
    company = Company(id=company_id, name=company_name, created_by=user.id)
    db.add(company)
    db.flush()
    org = Organisation(company_id=company_id, name=org_name)
    db.add(org)
    db.flush()
    db.add(Membership(company_id=company_id, org_id=org.id, user_id=user.id, role="owner"))
    db.flush()
    return company, org


def list_orgs(db: DB, user_id: uuid.UUID, restore: uuid.UUID | None) -> list[dict]:
    """Every organisation the person belongs to, across companies. Restores `restore` as the
    company set for the transaction afterwards."""
    out: list[dict] = []
    for company_id in user_companies(db, user_id):
        set_company(db, company_id)
        company = db.get(Company, company_id)
        rows = db.execute(
            select(Organisation, Membership.role)
            .join(Membership, Membership.org_id == Organisation.id)
            .where(Membership.user_id == user_id)
            .order_by(Organisation.created_at)
        ).all()
        for org, role in rows:
            out.append({"id": org.id, "name": org.name, "company_id": company_id,
                        "company_name": company.name if company else "", "role": role,
                        "created_at": org.created_at})
    set_company(db, restore)
    out.sort(key=lambda o: o["created_at"])
    return out

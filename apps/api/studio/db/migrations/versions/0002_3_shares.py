# SPDX-License-Identifier: AGPL-3.0-or-later
"""people-and-roles part 3: shares (guest access to single items of a project)

Revision ID: 0002_3
Revises: 0004_4
Create Date: 2026-12-10
"""
from alembic import op

from studio.config import APP_ROLE

revision = "0002_3"
down_revision = "0004_4"
branch_labels = None
depends_on = None

COMPANY = "nullif(current_setting('app.company_id', true), '')::uuid"


def upgrade() -> None:
    op.execute(f"""
create table shares (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null,
    project_id uuid not null,
    user_id uuid not null references users(id) on delete cascade,
    item_type text not null,
    item_id uuid not null,
    shared_by uuid references users(id) on delete set null,
    shared_at timestamptz not null default now(),
    revoked_at timestamptz,
    revoked_by uuid references users(id) on delete set null,
    foreign key (company_id, project_id) references projects(company_id, id) on delete cascade
);
create unique index shares_active on shares(project_id, user_id, item_type, item_id) where revoked_at is null;
create index shares_company_project on shares(company_id, project_id);

alter table shares enable row level security;
create policy tenant_isolation on shares using (company_id = {COMPANY}) with check (company_id = {COMPANY});
grant select, insert, update on shares to {APP_ROLE};
""")


def downgrade() -> None:
    op.execute("drop table if exists shares")

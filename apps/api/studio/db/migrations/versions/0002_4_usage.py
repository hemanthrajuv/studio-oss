# SPDX-License-Identifier: AGPL-3.0-or-later
"""people-and-roles part 4: the usage ledger (usage_events), append-only for the app role

Revision ID: 0002_4
Revises: 0002_2
Create Date: 2026-12-10

`studio_app` may only SELECT and INSERT usage entries: corrections are new rows that name the row
they correct, so the database itself keeps the ledger append-only.
"""
from alembic import op

from studio.config import APP_ROLE

revision = "0002_4"
down_revision = "0002_2"
branch_labels = None
depends_on = None

COMPANY = "nullif(current_setting('app.company_id', true), '')::uuid"


def upgrade() -> None:
    op.execute(f"""
create table usage_events (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    project_id uuid,
    user_id uuid references users(id) on delete set null,
    at timestamptz not null default now(),
    source text not null check (source in ('llm', 'generation', 'render', 'other')),
    provider text not null,
    model text not null,
    cost_usd numeric(12, 6) not null default 0,
    gpu_seconds numeric(14, 3) not null default 0,
    ok boolean not null default true,
    ref_kind text not null,
    ref_id text not null,
    corrects_id uuid references usage_events(id),
    unique (ref_kind, ref_id),
    check (corrects_id is null or (cost_usd <= 0 and gpu_seconds <= 0))
);
create index usage_events_company_at on usage_events(company_id, at);
create index usage_events_company_project_at on usage_events(company_id, project_id, at);
create index usage_events_company_user_at on usage_events(company_id, user_id, at);

alter table usage_events enable row level security;
create policy tenant_isolation on usage_events
    using (company_id = {COMPANY}) with check (company_id = {COMPANY});

revoke all on usage_events from {APP_ROLE};
grant select, insert on usage_events to {APP_ROLE};
""")


def downgrade() -> None:
    op.execute("drop table if exists usage_events")

# SPDX-License-Identifier: AGPL-3.0-or-later
"""projects-and-board part 2: the append-only activity log

Revision ID: 0003_2
Revises: 0003_1
Create Date: 2026-12-10

The app role gets INSERT and SELECT only: entries can never be edited or deleted through the API.
"""
from alembic import op

from studio.config import APP_ROLE

revision = "0003_2"
down_revision = "0003_1"
branch_labels = None
depends_on = None

COMPANY = "nullif(current_setting('app.company_id', true), '')::uuid"


def upgrade() -> None:
    op.execute(f"""
create table activity (
    id bigserial primary key,
    company_id uuid not null,
    project_id uuid not null,
    at timestamptz not null default clock_timestamp(),
    actor_id uuid references users(id) on delete set null,
    via text not null check (via in ('app', 'copilot', 'token', 'system')),
    verb text not null,
    item_type text not null,
    item_id text,
    summary text not null,
    data jsonb not null default '{{}}'::jsonb,
    foreign key (company_id, project_id) references projects(company_id, id) on delete cascade
);
create index activity_project_at on activity(company_id, project_id, at desc, id desc);
create index activity_project_item on activity(company_id, project_id, item_type, item_id);
create index activity_project_actor on activity(company_id, project_id, actor_id, at desc);

alter table activity enable row level security;
create policy tenant_isolation on activity
    using (company_id = {COMPANY}) with check (company_id = {COMPANY});
grant select, insert on activity to {APP_ROLE};
grant usage, select on sequence activity_id_seq to {APP_ROLE};
""")


def downgrade() -> None:
    op.execute("drop table if exists activity")

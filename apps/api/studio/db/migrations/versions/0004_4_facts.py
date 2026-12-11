# SPDX-License-Identifier: AGPL-3.0-or-later
"""development-stages part 4: story facts and their history

Revision ID: 0004_4
Revises: 0004_2
Create Date: 2026-12-10

A fact's text is unique per project ignoring case and surrounding spaces. Facts are never deleted
(skipped is a status); every change is kept in `fact_events` (insert and read only for the app role).
"""
from alembic import op

from studio.config import APP_ROLE

revision = "0004_4"
down_revision = "0004_2"
branch_labels = None
depends_on = None

COMPANY = "nullif(current_setting('app.company_id', true), '')::uuid"


def upgrade() -> None:
    op.execute("""
create table story_facts (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null,
    project_id uuid not null,
    text text not null check (length(btrim(text)) between 1 and 2000),
    kind text not null check (kind in ('decided', 'true', 'open')),
    where_ref text not null default '',
    source text,
    status text not null default 'proposed' check (status in ('proposed', 'kept', 'skipped')),
    origin_type text not null check (origin_type in ('version', 'critique', 'hand', 'research')),
    origin_id uuid,
    created_by uuid references users(id) on delete set null,
    created_at timestamptz not null default clock_timestamp(),
    updated_at timestamptz not null default clock_timestamp(),
    unique (company_id, id),
    foreign key (company_id, project_id) references projects(company_id, id) on delete cascade
);
create unique index story_facts_text on story_facts(project_id, lower(btrim(text)));
create index story_facts_project on story_facts(company_id, project_id, status, created_at);

create table fact_events (
    id bigserial primary key,
    company_id uuid not null,
    fact_id uuid not null,
    by uuid references users(id) on delete set null,
    at timestamptz not null default clock_timestamp(),
    field text not null,
    old text,
    new text,
    foreign key (company_id, fact_id) references story_facts(company_id, id) on delete cascade
);
create index fact_events_fact on fact_events(company_id, fact_id, at);
""")
    for t in ("story_facts", "fact_events"):
        op.execute(f"alter table {t} enable row level security")
        op.execute(f"create policy tenant_isolation on {t} "
                   f"using (company_id = {COMPANY}) with check (company_id = {COMPANY})")
    op.execute(f"""
grant select, insert, update on story_facts to {APP_ROLE};
grant select, insert on fact_events to {APP_ROLE};
grant usage, select on sequence fact_events_id_seq to {APP_ROLE};
""")


def downgrade() -> None:
    op.execute("drop table if exists fact_events, story_facts cascade")

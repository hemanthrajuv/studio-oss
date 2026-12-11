# SPDX-License-Identifier: AGPL-3.0-or-later
"""development-stages part 2: the logline brainstorm (ideas, votes, history)

Revision ID: 0004_2
Revises: 0002_4
Create Date: 2026-12-10

One chosen logline per project (partial unique index). Ideas are never deleted (cut is a status);
every change is kept in `idea_events`, which the app role may only insert and read.
"""
from alembic import op

from studio.config import APP_ROLE

revision = "0004_2"
down_revision = "0002_4"
branch_labels = None
depends_on = None

COMPANY = "nullif(current_setting('app.company_id', true), '')::uuid"


def upgrade() -> None:
    op.execute("""
create table ideas (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null,
    project_id uuid not null,
    text text not null check (length(btrim(text)) between 1 and 2000),
    by_user_id uuid references users(id) on delete set null,
    by_model boolean not null default false,
    model text,
    model_call_id uuid,
    status text not null default 'idea' check (status in ('idea', 'kept', 'cut')),
    chosen boolean not null default false,
    created_at timestamptz not null default clock_timestamp(),
    updated_at timestamptz not null default clock_timestamp(),
    updated_by uuid references users(id) on delete set null,
    unique (company_id, id),
    foreign key (company_id, project_id) references projects(company_id, id) on delete cascade
);
create index ideas_project on ideas(company_id, project_id, created_at);
create unique index ideas_one_chosen on ideas(project_id) where chosen;

create table idea_votes (
    company_id uuid not null,
    idea_id uuid not null,
    user_id uuid not null references users(id) on delete cascade,
    at timestamptz not null default now(),
    primary key (idea_id, user_id),
    foreign key (company_id, idea_id) references ideas(company_id, id) on delete cascade
);

create table idea_events (
    id bigserial primary key,
    company_id uuid not null,
    idea_id uuid not null,
    by uuid references users(id) on delete set null,
    at timestamptz not null default clock_timestamp(),
    action text not null,
    old_text text,
    new_text text,
    foreign key (company_id, idea_id) references ideas(company_id, id) on delete cascade
);
create index idea_events_idea on idea_events(company_id, idea_id, at);
""")
    for t in ("ideas", "idea_votes", "idea_events"):
        op.execute(f"alter table {t} enable row level security")
        op.execute(f"create policy tenant_isolation on {t} "
                   f"using (company_id = {COMPANY}) with check (company_id = {COMPANY})")
    op.execute(f"""
grant select, insert, update on ideas to {APP_ROLE};
grant select, insert, delete on idea_votes to {APP_ROLE};
grant select, insert on idea_events to {APP_ROLE};
grant usage, select on sequence idea_events_id_seq to {APP_ROLE};
""")


def downgrade() -> None:
    op.execute("drop table if exists idea_events, idea_votes, ideas cascade")

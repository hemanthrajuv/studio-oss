# SPDX-License-Identifier: AGPL-3.0-or-later
"""development-stages part 3: critiques and their line-anchored notes

Revision ID: 0004_3
Revises: 0002_3
Create Date: 2026-12-10

A critique belongs to one script version and takes the next number of the project's shared round
counter. Critiques and their notes are append-only for the app role (select and insert only): a second
critique of the same draft is a new row, the first stays on record.
"""
from alembic import op

from studio.config import APP_ROLE

revision = "0004_3"
down_revision = "0002_3"
branch_labels = None
depends_on = None

COMPANY = "nullif(current_setting('app.company_id', true), '')::uuid"
TABLES = ["critiques", "critique_notes"]


def upgrade() -> None:
    op.execute("""
create table critiques (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null,
    project_id uuid not null,
    version_id uuid not null,
    round int not null check (round >= 1),
    body_md text not null,
    data jsonb not null,
    rubric_id text not null,
    rubric_version int not null,
    score numeric(5, 4) not null check (score >= 0 and score <= 1),
    passed boolean not null,
    lineage jsonb not null default '{}'::jsonb,
    created_by uuid references users(id) on delete set null,
    created_at timestamptz not null default clock_timestamp(),
    unique (company_id, id),
    foreign key (company_id, version_id) references work_versions(company_id, id) on delete cascade,
    foreign key (company_id, project_id) references projects(company_id, id) on delete cascade
);
create index critiques_version on critiques(company_id, version_id, created_at);
create index critiques_project on critiques(company_id, project_id, round);

create table critique_notes (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null,
    critique_id uuid not null,
    position int not null,
    kind text not null check (kind in ('false', 'fix', 'gap', 'audit')),
    quote text not null default '',
    line_from int,
    line_to int,
    located boolean not null,
    issue text not null default '',
    fix text not null default '',
    criterion_id text,
    check (located = (line_from is not null and line_to is not null)),
    foreign key (company_id, critique_id) references critiques(company_id, id) on delete cascade
);
create index critique_notes_critique on critique_notes(company_id, critique_id, position);
""")
    for t in TABLES:
        op.execute(f"alter table {t} enable row level security")
        op.execute(f"create policy tenant_isolation on {t} "
                   f"using (company_id = {COMPANY}) with check (company_id = {COMPANY})")
    op.execute(f"grant select, insert on critiques, critique_notes to {APP_ROLE}")


def downgrade() -> None:
    op.execute("drop table if exists critique_notes, critiques cascade")

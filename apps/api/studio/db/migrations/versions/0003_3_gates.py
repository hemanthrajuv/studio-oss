# SPDX-License-Identifier: AGPL-3.0-or-later
"""projects-and-board part 3: gate checklist ticks and gate passes

Revision ID: 0003_3
Revises: 0003_2
Create Date: 2026-12-10

A pass is never deleted: reopening sets reopened_at/by/reason on the latest pass, and passing again
inserts a new row. The app role has no DELETE on either table.
"""
from alembic import op

from studio.config import APP_ROLE

revision = "0003_3"
down_revision = "0003_2"
branch_labels = None
depends_on = None

COMPANY = "nullif(current_setting('app.company_id', true), '')::uuid"


def upgrade() -> None:
    op.execute("""
create table gate_checks (
    company_id uuid not null,
    stage_id uuid not null,
    idx int not null check (idx >= 0),
    checked boolean not null,
    by uuid references users(id) on delete set null,
    at timestamptz not null default now(),
    primary key (stage_id, idx),
    foreign key (company_id, stage_id) references project_stages(company_id, id) on delete cascade
);

create table gate_passes (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null,
    project_id uuid not null,
    stage_id uuid not null,
    passed_by uuid references users(id) on delete set null,
    passed_at timestamptz not null default clock_timestamp(),
    anyway boolean not null default false,
    open_checks jsonb not null default '[]'::jsonb,
    reason text,
    approved_versions jsonb not null default '{}'::jsonb,
    reopened_at timestamptz,
    reopened_by uuid references users(id) on delete set null,
    reopen_reason text,
    check (not anyway or length(coalesce(reason, '')) > 0),
    foreign key (company_id, project_id) references projects(company_id, id) on delete cascade,
    foreign key (company_id, stage_id) references project_stages(company_id, id) on delete cascade
);
create index gate_passes_stage on gate_passes(company_id, stage_id, passed_at desc);
create index gate_passes_project on gate_passes(company_id, project_id);
""")
    for t in ("gate_checks", "gate_passes"):
        op.execute(f"alter table {t} enable row level security")
        op.execute(f"create policy tenant_isolation on {t} "
                   f"using (company_id = {COMPANY}) with check (company_id = {COMPANY})")
        op.execute(f"grant select, insert, update on {t} to {APP_ROLE}")


def downgrade() -> None:
    op.execute("drop table if exists gate_passes; drop table if exists gate_checks;")

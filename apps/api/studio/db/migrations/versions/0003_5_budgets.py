# SPDX-License-Identifier: AGPL-3.0-or-later
"""projects-and-board part 5: budgets (append-only), budget alerts, usage_events.stage_id

Revision ID: 0003_5
Revises: 0005_1
Create Date: 2026-12-11

A budget is never edited: setting it again adds a row, and the current budget of a project (stage_id
null) or stage is its latest row. The app role may only INSERT and SELECT budgets and alerts; an alert's
primary key (budget, metric, threshold) makes each threshold fire once per budget.
"""
from alembic import op

from studio.config import APP_ROLE

revision = "0003_5"
down_revision = "0005_1"
branch_labels = None
depends_on = None

COMPANY = "nullif(current_setting('app.company_id', true), '')::uuid"


def upgrade() -> None:
    op.execute("""
create table budgets (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null,
    project_id uuid not null,
    stage_id uuid,
    credits_usd numeric(12, 2) check (credits_usd is null or credits_usd >= 0),
    gpu_hours numeric(10, 2) check (gpu_hours is null or gpu_hours >= 0),
    set_by uuid references users(id) on delete set null,
    set_at timestamptz not null default clock_timestamp(),
    unique (company_id, id),
    foreign key (company_id, project_id) references projects(company_id, id) on delete cascade,
    foreign key (company_id, stage_id) references project_stages(company_id, id)
);
create index budgets_current on budgets(company_id, project_id, stage_id, set_at desc);

create table budget_alerts (
    budget_id uuid not null,
    company_id uuid not null,
    metric text not null check (metric in ('credits', 'gpu_hours')),
    threshold int not null check (threshold in (80, 100)),
    at timestamptz not null default now(),
    primary key (budget_id, metric, threshold),
    foreign key (company_id, budget_id) references budgets(company_id, id) on delete cascade
);

alter table usage_events add column stage_id uuid;
create index usage_events_project_stage on usage_events(company_id, project_id, stage_id);
""")
    for t in ("budgets", "budget_alerts"):
        op.execute(f"alter table {t} enable row level security")
        op.execute(f"create policy tenant_isolation on {t} "
                   f"using (company_id = {COMPANY}) with check (company_id = {COMPANY})")
        op.execute(f"grant select, insert on {t} to {APP_ROLE}")


def downgrade() -> None:
    op.execute("""
drop index if exists usage_events_project_stage;
alter table usage_events drop column if exists stage_id;
drop table if exists budget_alerts;
drop table if exists budgets;
""")

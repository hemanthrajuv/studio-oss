# SPDX-License-Identifier: AGPL-3.0-or-later
"""workflows part 1 (the design's `workflows_0001`, renumbered 0013_1 by the migration rule): workflow
templates, their append-only versions, runs and step runs

Revision ID: 0013_1
Revises: 0010_1
Create Date: 2026-12-11

Tenant tables with row-level security. `workflow_template_versions` is append-only: the app role may only
INSERT and SELECT it. The built-in Film pipeline is code-defined (no rows); a run of it stores
`template_ref = 'builtin:film-pipeline'` and no `template_version_id`. Every run keeps the definition it
runs (`definition`), so a later template version never changes a run.
"""
from alembic import op

from studio.config import APP_ROLE

revision = "0013_1"
down_revision = "0010_1"
branch_labels = None
depends_on = None

COMPANY = "nullif(current_setting('app.company_id', true), '')::uuid"
TENANT = ("workflow_templates", "workflow_template_versions", "workflow_runs", "workflow_step_runs")


def upgrade() -> None:
    op.execute("""
create table workflow_templates (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    name text not null check (length(name) between 1 and 200),
    description text not null default '',
    builtin boolean not null default false check (not builtin),
    source_template_id text,
    source_version int,
    archived_at timestamptz,
    created_by uuid references users(id) on delete set null,
    created_at timestamptz not null default clock_timestamp(),
    updated_at timestamptz not null default clock_timestamp(),
    unique (company_id, id)
);

create table workflow_template_versions (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null,
    template_id uuid not null,
    version int not null check (version >= 1),
    definition jsonb not null,
    note text not null default '',
    created_by uuid references users(id) on delete set null,
    created_at timestamptz not null default clock_timestamp(),
    unique (company_id, id),
    unique (template_id, version),
    foreign key (company_id, template_id) references workflow_templates(company_id, id) on delete cascade
);

create table workflow_runs (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null,
    project_id uuid not null,
    template_ref text not null,
    template_version_id uuid,
    template_version int not null,
    template_name text not null default '',
    definition jsonb not null,
    mode text not null check (mode in ('reviewed', 'draft')),
    state text not null default 'running'
        check (state in ('running', 'waiting_review', 'paused', 'succeeded', 'failed', 'cancelled')),
    pause_reason text check (pause_reason is null or pause_reason in
        ('round_cap', 'budget', 'permission', 'needs_human', 'by_person', 'step_failed')),
    pause_detail text,
    max_rounds int not null default 3 check (max_rounds between 1 and 10),
    budget_usd numeric(12, 4) not null default 0 check (budget_usd >= 0),
    spent_usd numeric(12, 4) not null default 0 check (spent_usd >= 0),
    quote jsonb,
    accepted_by uuid references users(id) on delete set null,
    accepted_at timestamptz,
    started_by uuid references users(id) on delete set null,
    created_at timestamptz not null default clock_timestamp(),
    updated_at timestamptz not null default clock_timestamp(),
    ended_at timestamptz,
    unique (company_id, id),
    foreign key (company_id, project_id) references projects(company_id, id) on delete cascade,
    foreign key (company_id, template_version_id) references workflow_template_versions(company_id, id)
        on delete restrict
);
create index workflow_runs_project on workflow_runs(company_id, project_id, created_at desc);

create table workflow_step_runs (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null,
    run_id uuid not null,
    step_key text not null,
    round int not null check (round >= 1),
    state text not null default 'queued' check (state in
        ('queued', 'running', 'judging', 'waiting_review', 'passed', 'failed', 'cancelled', 'capped')),
    job_id uuid references jobs(id) on delete set null,
    step_job_id uuid references jobs(id) on delete set null,
    judge_job_id uuid references jobs(id) on delete set null,
    inputs jsonb not null default '{}'::jsonb,
    output_ref jsonb,
    judge_score numeric(5, 4),
    judge_reasons jsonb,
    judge_model_call_id uuid,
    judge_advisory boolean not null default false,
    needs_look boolean not null default false,
    prompt_version_id uuid,
    model text,
    cost_usd numeric(12, 6) not null default 0,
    trace_id uuid,
    error text,
    started_at timestamptz not null default clock_timestamp(),
    ended_at timestamptz,
    unique (company_id, id),
    unique (run_id, step_key, round),
    foreign key (company_id, run_id) references workflow_runs(company_id, id) on delete cascade
);
create index workflow_step_runs_job on workflow_step_runs(company_id, job_id);
""")
    for t in TENANT:
        op.execute(f"""
alter table {t} enable row level security;
create policy tenant_isolation on {t} using (company_id = {COMPANY}) with check (company_id = {COMPANY});
""")
    op.execute(f"""
grant select, insert on workflow_template_versions to {APP_ROLE};
grant select, insert, update on workflow_templates, workflow_runs, workflow_step_runs to {APP_ROLE};
""")


def downgrade() -> None:
    op.execute("""
drop table if exists workflow_step_runs;
drop table if exists workflow_runs;
drop table if exists workflow_template_versions;
drop table if exists workflow_templates;
""")

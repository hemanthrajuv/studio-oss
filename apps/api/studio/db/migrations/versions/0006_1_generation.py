# SPDX-License-Identifier: AGPL-3.0-or-later
"""generation-core part 1: providers, model settings and licences, quotes, runs, presets

Revision ID: 0006_1
Revises: 0004_3
Create Date: 2026-12-10

Tenant tables (RLS): provider_accounts, model_settings, model_licences, project_usage, comfy_workflows,
quotes, generation_runs. Global tables, read-only to the app role: model_catalog (rebuilt from the
loaded providers at start-up) and preset_entries (written by the pack loader at start-up).
Every project gets a project_usage row (private): existing ones by backfill, new ones by trigger.
Keyframes and shot references, which point at shots and locks, are part 2 (0006_2).
"""
from alembic import op

from studio.config import APP_ROLE

revision = "0006_1"
down_revision = "0004_3"
branch_labels = None
depends_on = None

COMPANY = "nullif(current_setting('app.company_id', true), '')::uuid"
TENANT = ("provider_accounts", "model_settings", "model_licences", "project_usage", "comfy_workflows",
          "quotes", "generation_runs")


def upgrade() -> None:
    op.execute("""
create table provider_accounts (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    provider_id text not null,
    config jsonb not null default '{}'::jsonb,
    secret_ct bytea,
    secret_nonce bytea,
    secret_last4 text,
    updated_by uuid references users(id) on delete set null,
    updated_at timestamptz not null default now(),
    last_test jsonb,
    unique (company_id, provider_id),
    check ((secret_ct is null) = (secret_nonce is null))
);

create table model_catalog (
    model_id text primary key,
    provider_id text not null,
    label text not null,
    kind text not null check (kind in ('image', 'video', 'audio')),
    operations text[] not null default '{}',
    max_refs integer not null default 0,
    supports_seed boolean not null default true,
    supports_cancel boolean not null default false,
    price_basis text not null default '',
    notes text not null default '',
    requires_account boolean not null default true,
    updated_at timestamptz not null default now()
);

create table model_settings (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    project_id uuid references projects(id) on delete cascade,
    step text not null check (step in ('keyframe_draft', 'keyframe_final', 'image_edit', 'video_draft',
                                       'video_final', 'video_region_edit', 'music', 'voice')),
    band text,
    model_id text not null,
    params jsonb not null default '{}'::jsonb,
    updated_by uuid references users(id) on delete set null,
    updated_at timestamptz not null default now(),
    unique nulls not distinct (company_id, project_id, step, band)
);

create table model_licences (
    company_id uuid not null references companies(id) on delete cascade,
    model_id text not null,
    commercial_use boolean,
    research_only boolean,
    barred_territories text[],
    credit_line text,
    source_url text,
    checked_at date,
    updated_by uuid references users(id) on delete set null,
    updated_at timestamptz not null default now(),
    primary key (company_id, model_id)
);

create table project_usage (
    project_id uuid primary key references projects(id) on delete cascade,
    company_id uuid not null references companies(id) on delete cascade,
    intended_use text not null default 'private' check (intended_use in ('private', 'commercial', 'client')),
    territories text[] not null default '{}',
    updated_by uuid references users(id) on delete set null,
    updated_at timestamptz not null default now()
);
insert into project_usage (project_id, company_id) select id, company_id from projects;
create function project_usage_default() returns trigger language plpgsql as $$
begin
    insert into project_usage (project_id, company_id) values (new.id, new.company_id)
    on conflict (project_id) do nothing;
    return new;
end $$;
create trigger project_usage_default after insert on projects
    for each row execute function project_usage_default();

create table comfy_workflows (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    name text not null check (name ~ '^[a-z0-9][a-z0-9_-]{0,62}$'),
    label text not null default '',
    kind text not null check (kind in ('image', 'video', 'audio')),
    operation text not null,
    graph jsonb not null,
    bindings jsonb not null,
    defaults jsonb not null default '{}'::jsonb,
    version integer not null default 1,
    default_gpu_seconds numeric(12, 3) not null default 30,
    max_refs integer not null default 0,
    created_by uuid references users(id) on delete set null,
    updated_at timestamptz not null default now(),
    unique (company_id, name)
);

create table quotes (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    project_id uuid not null references projects(id) on delete cascade,
    created_by uuid references users(id) on delete set null,
    purpose text not null,
    request jsonb not null,
    items jsonb not null default '[]'::jsonb,
    total_usd numeric(12, 4) not null default 0,
    gpu_seconds numeric(14, 3) not null default 0,
    warnings jsonb not null default '[]'::jsonb,
    expires_at timestamptz not null default now() + interval '15 minutes',
    state text not null default 'open' check (state in ('open', 'accepted', 'refused', 'expired', 'used')),
    accepted_by uuid references users(id) on delete set null,
    accepted_at timestamptz,
    accepted_via text check (accepted_via in ('app', 'copilot', 'token', 'workflow_run', 'auto')),
    accepted_run_id uuid,
    acknowledged jsonb not null default '[]'::jsonb,
    replaced_by uuid references quotes(id) on delete set null,
    retry_of uuid,
    created_at timestamptz not null default now()
);
create index quotes_project on quotes(company_id, project_id, created_at);

create table generation_runs (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    project_id uuid references projects(id) on delete cascade,
    job_id uuid references jobs(id) on delete set null,
    created_by uuid references users(id) on delete set null,
    provider_id text not null,
    model_id text not null,
    operation text not null,
    request jsonb not null default '{}'::jsonb,
    quote_id uuid references quotes(id) on delete set null,
    provider_handle jsonb,
    state text not null default 'running' check (state in ('running', 'succeeded', 'failed', 'cancelled')),
    error text,
    attempts integer not null default 1,
    cost_usd numeric(12, 6) not null default 0,
    gpu_seconds numeric(14, 3),
    wall_s numeric(12, 3),
    peak_vram_mb numeric(12, 1),
    charged boolean not null default false,
    output_media_ids uuid[] not null default '{}',
    retry_of uuid references generation_runs(id) on delete set null,
    target jsonb not null default '{}'::jsonb,
    started_at timestamptz not null default now(),
    finished_at timestamptz
);
create index generation_runs_project on generation_runs(company_id, project_id, started_at);
create index generation_runs_job on generation_runs(job_id);
create index generation_runs_model on generation_runs(company_id, model_id, finished_at);

create table preset_entries (
    pack_id text not null,
    pack_version text not null,
    entry_id text not null,
    "group" text not null,
    label text not null,
    phrase text not null,
    why text not null default '',
    sources jsonb not null default '[]'::jsonb,
    match jsonb not null default '{}'::jsonb,
    position integer not null default 0,
    primary key (pack_id, entry_id)
);
""")
    for t in TENANT:
        op.execute(f"""
alter table {t} enable row level security;
create policy tenant_isolation on {t} using (company_id = {COMPANY}) with check (company_id = {COMPANY});
""")
    op.execute(f"""
grant select, insert, update, delete on provider_accounts, model_settings, model_licences, comfy_workflows
    to {APP_ROLE};
grant select, insert, update on project_usage, quotes, generation_runs to {APP_ROLE};
grant select on model_catalog, preset_entries to {APP_ROLE};
""")


def downgrade() -> None:
    op.execute("""
drop trigger if exists project_usage_default on projects;
drop function if exists project_usage_default();
drop table if exists preset_entries;
drop table if exists generation_runs;
drop table if exists quotes;
drop table if exists comfy_workflows;
drop table if exists project_usage;
drop table if exists model_licences;
drop table if exists model_settings;
drop table if exists model_catalog;
drop table if exists provider_accounts;
""")

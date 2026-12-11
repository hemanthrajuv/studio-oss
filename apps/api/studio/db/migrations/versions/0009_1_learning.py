# SPDX-License-Identifier: AGPL-3.0-or-later
"""learning-loop part 1: traces, company prompt and rubric state, rejection clusters, evals, craft index

Revision ID: 0009_1
Revises: 0006_3
Create Date: 2026-12-11

Tenant tables (RLS): traces, trace_spans, company_prompts, company_prompt_versions, prompt_promotions,
rejection_clusters, company_rubrics, company_rubric_versions, eval_sets, eval_cases, eval_runs, eval_results.
Instance-wide tables, read-only to the app role: pack_entries and packs_installed (written by the pack
loader as the owner). Shipped prompts, rubrics and eval cases are not here: they live in the library file
(library/library.sqlite); version ids are uuids shared with it, so no foreign key points at them.
Company versions are immutable (text, variables, criteria) and prompt_promotions is append-only.
"""
from alembic import op

from studio.config import APP_ROLE

revision = "0009_1"
down_revision = "0006_3"
branch_labels = None
depends_on = None

COMPANY = "nullif(current_setting('app.company_id', true), '')::uuid"
TENANT = ("traces", "trace_spans", "company_prompts", "company_prompt_versions", "prompt_promotions",
          "rejection_clusters", "company_rubrics", "company_rubric_versions", "eval_sets", "eval_cases",
          "eval_runs", "eval_results")


def upgrade() -> None:
    op.execute("""
create table traces (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    project_id uuid references projects(id) on delete cascade,
    job_id uuid unique references jobs(id) on delete set null,
    kind text not null,
    title text not null default '',
    workflow text,
    status text not null default 'running' check (status in ('running', 'done', 'failed', 'cancelled')),
    started_at timestamptz not null default now(),
    ended_at timestamptz,
    duration_ms integer,
    cost_usd numeric(12, 6),
    subject_kind text,
    subject_id uuid
);
create index traces_company on traces(company_id, started_at desc);
create index traces_subject on traces(subject_kind, subject_id);

create table trace_spans (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    trace_id uuid not null references traces(id) on delete cascade,
    parent_id uuid references trace_spans(id) on delete cascade,
    kind text not null check (kind in ('llm', 'generation', 'judge', 'human', 'step')),
    name text not null,
    started_at timestamptz not null default now(),
    duration_ms integer,
    model text,
    prompt_version_id uuid,
    tokens_in integer,
    tokens_out integer,
    cost_usd numeric(12, 6),
    input_excerpt text,
    output_excerpt text,
    payload_asset_id uuid references assets(id) on delete set null,
    refs jsonb not null default '{}'::jsonb,
    error text,
    flag boolean not null default false
);
create index trace_spans_trace on trace_spans(trace_id, started_at);

create table company_prompts (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    prompt_key text not null,
    live_version_id uuid not null,
    live_origin text not null check (live_origin in ('library', 'company')),
    live_at timestamptz not null default now(),
    live_by uuid references users(id) on delete set null,
    unique (company_id, prompt_key)
);

create table company_prompt_versions (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    prompt_key text not null,
    base_version_id uuid,
    label text not null,
    text text not null,
    variables text[] not null default '{}',
    status text not null default 'candidate' check (status in ('candidate', 'retired')),
    why text not null default '',
    source text not null check (source in ('person', 'cluster')),
    source_ref text,
    created_by uuid references users(id) on delete set null,
    created_at timestamptz not null default now(),
    unique (company_id, prompt_key, label)
);
create index company_prompt_versions_key on company_prompt_versions(company_id, prompt_key);

create table prompt_promotions (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    prompt_key text not null,
    from_version_id uuid,
    to_version_id uuid not null,
    kind text not null check (kind in ('seed', 'promote', 'rollback')),
    evidence jsonb not null default '{}'::jsonb,
    promoted_by uuid references users(id) on delete set null,
    promoted_at timestamptz not null default now()
);
create index prompt_promotions_key on prompt_promotions(company_id, prompt_key, promoted_at);

create table rejection_clusters (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    reason_code text not null,
    prompt_key text,
    stage text not null default 'collecting',
    suggestion text,
    proposed_text text,
    suggestion_entry_ids text[] not null default '{}',
    candidate_version_id uuid,
    live_at timestamptz,
    first_flag_at timestamptz not null default now(),
    last_flag_at timestamptz not null default now(),
    unique nulls not distinct (company_id, reason_code, prompt_key)
);

create table company_rubrics (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    rubric_key text not null,
    live_version_id uuid not null,
    live_origin text not null check (live_origin in ('library', 'company')),
    live_at timestamptz not null default now(),
    live_by uuid references users(id) on delete set null,
    unique (company_id, rubric_key)
);

create table company_rubric_versions (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    rubric_key text not null,
    base_version_id uuid,
    label text not null,
    criteria jsonb not null,
    pass_threshold numeric(4, 3) not null check (pass_threshold > 0 and pass_threshold <= 1),
    why text not null default '',
    created_by uuid references users(id) on delete set null,
    created_at timestamptz not null default now(),
    unique (company_id, rubric_key, label)
);

create table eval_sets (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    name text not null,
    prompt_key text,
    rubric_key text,
    created_by uuid references users(id) on delete set null,
    created_at timestamptz not null default now()
);

create table eval_cases (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    set_id uuid not null references eval_sets(id) on delete cascade,
    inputs jsonb not null default '{}'::jsonb,
    human_verdict text check (human_verdict in ('approved', 'rejected')),
    from_subject_kind text,
    from_subject_id uuid,
    created_by uuid references users(id) on delete set null,
    created_at timestamptz not null default now()
);

create table eval_runs (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    project_id uuid references projects(id) on delete set null,
    prompt_key text not null,
    candidate_version_id uuid not null,
    live_version_id uuid not null,
    rubric_version_id uuid not null,
    eval_set_ref text not null,
    case_ids text[] not null default '{}',
    quote_id uuid references quotes(id) on delete set null,
    status text not null default 'queued'
        check (status in ('queued', 'running', 'done', 'failed', 'cancelled')),
    candidate_mean numeric(6, 4),
    live_mean numeric(6, 4),
    candidate_passed integer,
    live_passed integer,
    cases integer not null default 0,
    won boolean,
    cost_usd numeric(12, 6),
    job_id uuid references jobs(id) on delete set null,
    trace_id uuid references traces(id) on delete set null,
    created_by uuid references users(id) on delete set null,
    created_at timestamptz not null default now(),
    finished_at timestamptz
);
create index eval_runs_candidate on eval_runs(company_id, prompt_key, candidate_version_id);

create table eval_results (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    run_id uuid not null references eval_runs(id) on delete cascade,
    case_id text not null,
    variant text not null check (variant in ('candidate', 'live')),
    output_ref jsonb not null default '{}'::jsonb,
    score numeric(6, 4),
    passed boolean,
    criteria jsonb not null default '[]'::jsonb,
    created_at timestamptz not null default now(),
    unique (run_id, case_id, variant)
);

create table packs_installed (
    name text primary key,
    version text,
    licence text,
    path text not null,
    digest text not null default '',
    status text not null check (status in ('ok', 'invalid')),
    error text,
    entries integer not null default 0,
    loaded_at timestamptz not null default now()
);

create table pack_entries (
    pack text not null references packs_installed(name) on delete cascade,
    pack_version text not null,
    entry_id text not null,
    kind text not null,
    title text not null,
    body jsonb not null default '{}'::jsonb,
    sources jsonb not null default '[]'::jsonb,
    licence text not null,
    search_text text not null default '',
    search tsvector generated always as (to_tsvector('english', search_text)) stored,
    file text,
    file_sha256 text,
    primary key (pack, entry_id)
);
create index pack_entries_search on pack_entries using gin (search);
create index pack_entries_kind on pack_entries(kind);

alter table model_calls add column prompt_version_id uuid;

-- Company versions are immutable: a new text is a new version.
create function company_version_immutable() returns trigger language plpgsql as $$
begin
    if tg_table_name = 'company_prompt_versions' then
        if (new.text, new.variables, new.prompt_key, new.base_version_id, new.label, new.company_id)
           is distinct from (old.text, old.variables, old.prompt_key, old.base_version_id, old.label, old.company_id)
        then
            raise exception 'company prompt versions are immutable; make a new version instead'
                using errcode = 'check_violation';
        end if;
    else
        if (new.criteria, new.pass_threshold, new.rubric_key, new.base_version_id, new.label, new.company_id)
           is distinct from (old.criteria, old.pass_threshold, old.rubric_key, old.base_version_id, old.label,
                             old.company_id)
        then
            raise exception 'company rubric versions are immutable; make a new version instead'
                using errcode = 'check_violation';
        end if;
    end if;
    return new;
end $$;
create trigger company_prompt_versions_immutable before update on company_prompt_versions
    for each row execute function company_version_immutable();
create trigger company_rubric_versions_immutable before update on company_rubric_versions
    for each row execute function company_version_immutable();

-- Promotions are a log: rows are added, never changed.
create function prompt_promotions_append_only() returns trigger language plpgsql as $$
begin
    raise exception 'prompt_promotions is append-only' using errcode = 'check_violation';
end $$;
create trigger prompt_promotions_append_only before update on prompt_promotions
    for each row execute function prompt_promotions_append_only();
""")
    for t in TENANT:
        op.execute(f"""
alter table {t} enable row level security;
create policy tenant_isolation on {t} using (company_id = {COMPANY}) with check (company_id = {COMPANY});
""")
    op.execute(f"""
grant select, insert, update on traces, trace_spans, company_prompts, company_rubrics, rejection_clusters,
    eval_runs to {APP_ROLE};
grant select, insert on company_prompt_versions, company_rubric_versions, prompt_promotions, eval_results
    to {APP_ROLE};
grant update (status) on company_prompt_versions to {APP_ROLE};
grant select, insert, update, delete on eval_sets, eval_cases to {APP_ROLE};
grant select on pack_entries, packs_installed to {APP_ROLE};
""")


def downgrade() -> None:
    op.execute("""
alter table model_calls drop column if exists prompt_version_id;
drop table if exists pack_entries;
drop table if exists packs_installed;
drop table if exists eval_results;
drop table if exists eval_runs;
drop table if exists eval_cases;
drop table if exists eval_sets;
drop table if exists company_rubric_versions;
drop table if exists company_rubrics;
drop table if exists rejection_clusters;
drop table if exists prompt_promotions;
drop table if exists company_prompt_versions;
drop table if exists company_prompts;
drop table if exists trace_spans;
drop table if exists traces;
drop function if exists prompt_promotions_append_only();
drop function if exists company_version_immutable();
""")

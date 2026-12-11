# SPDX-License-Identifier: AGPL-3.0-or-later
"""evals-and-arena part 1: variant and monitor runs, judges, calibration labels, and the arena

Revision ID: 0010_1
Revises: 0012_1
Create Date: 2026-12-11

`eval_runs` gains `mode` (compare | variants | monitor), `variants` ([{key, prompt_version_id, model}]),
`monitor_id` and `stopped_reason`; a variant or monitor run has no candidate/live pair, so those two columns
become nullable. `eval_results.variant` keeps its type (text) but loses learning-loop's candidate/live check:
it holds the variant key.

Tenant tables (RLS): eval_monitors, eval_settings, company_judges, label_tasks, label_items, labels,
calibrations, arena_pools, arena_contenders, arena_battles, arena_votes, arena_ratings. Labels and arena
votes are append-only (the app role may only insert and read them), so a vote can never be changed.
"""
from alembic import op

from studio.config import APP_ROLE

revision = "0010_1"
down_revision = "0012_1"
branch_labels = None
depends_on = None

COMPANY = "nullif(current_setting('app.company_id', true), '')::uuid"
TENANT = ("eval_monitors", "eval_settings", "company_judges", "label_tasks", "label_items", "labels",
          "calibrations", "arena_pools", "arena_contenders", "arena_battles", "arena_votes", "arena_ratings")


def upgrade() -> None:
    op.execute("""
create table eval_monitors (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    project_id uuid not null references projects(id) on delete cascade,
    prompt_key text not null,
    eval_set_ref text not null,
    rubric_version_id uuid not null,
    judge_ref text,
    model text not null,
    cadence text not null check (cadence in ('daily', 'weekly')),
    monthly_budget_usd numeric(12, 2) not null check (monthly_budget_usd > 0),
    run_quote_usd numeric(12, 6) not null default 0,
    approved_by uuid references users(id) on delete set null,
    approved_at timestamptz not null default now(),
    baseline_run_id uuid references eval_runs(id) on delete set null,
    tolerance numeric(5, 4) not null default 0.02 check (tolerance >= 0 and tolerance < 1),
    status text not null default 'active' check (status in ('active', 'paused', 'waiting_budget')),
    last_run_at timestamptz,
    next_run_at timestamptz,
    drift_at timestamptz,
    drift jsonb,
    created_by uuid references users(id) on delete set null,
    created_at timestamptz not null default now()
);
create index eval_monitors_prompt on eval_monitors(company_id, prompt_key);

alter table eval_runs
    add column mode text not null default 'compare' check (mode in ('compare', 'variants', 'monitor')),
    add column variants jsonb not null default '[]'::jsonb,
    add column monitor_id uuid references eval_monitors(id) on delete set null,
    add column stopped_reason text check (stopped_reason in ('budget', 'cancelled', 'error')),
    alter column candidate_version_id drop not null,
    alter column live_version_id drop not null;
alter table eval_runs drop constraint if exists eval_runs_status_check;
alter table eval_runs add constraint eval_runs_status_check
    check (status in ('queued', 'running', 'done', 'failed', 'cancelled', 'stopped'));
create index eval_runs_monitor on eval_runs(monitor_id, created_at desc);
alter table eval_results drop constraint if exists eval_results_variant_check;
alter table eval_results add constraint eval_results_variant_key check (length(variant) between 1 and 80);

create table eval_settings (
    company_id uuid primary key references companies(id) on delete cascade,
    kappa_min numeric(4, 3) not null default 0.6,
    false_pass_max numeric(4, 3) not null default 0.10,
    min_labels integer not null default 30 check (min_labels >= 1),
    arena_min_votes integer not null default 30 check (arena_min_votes >= 1),
    arena_min_voters integer not null default 3 check (arena_min_voters >= 1),
    updated_by uuid references users(id) on delete set null,
    updated_at timestamptz not null default now()
);

create table company_judges (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    judge_model text not null,
    judge_prompt_version text not null,
    rubric_key text not null,
    rubric_version_id uuid not null,
    rubric_label text not null,
    uses integer not null default 0,
    created_at timestamptz not null default now(),
    last_used_at timestamptz,
    unique (company_id, judge_model, judge_prompt_version, rubric_version_id)
);

create table label_tasks (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    judge_ref text not null,
    rubric_version_id uuid not null,
    sample jsonb not null default '{}'::jsonb,
    n integer not null default 0,
    status text not null default 'sampling' check (status in ('sampling', 'needs_scoring', 'open', 'done')),
    quote_id uuid references quotes(id) on delete set null,
    job_id uuid references jobs(id) on delete set null,
    created_by uuid references users(id) on delete set null,
    created_at timestamptz not null default now()
);
create index label_tasks_judge on label_tasks(company_id, judge_ref, created_at desc);

create table label_items (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    task_id uuid not null references label_tasks(id) on delete cascade,
    project_id uuid references projects(id) on delete cascade,
    position integer not null,
    output_ref jsonb not null,
    inputs jsonb not null default '{}'::jsonb,
    judge_result jsonb not null,
    created_at timestamptz not null default now(),
    unique (task_id, position)
);

create table labels (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    item_id uuid not null references label_items(id) on delete cascade,
    labeller_id uuid not null references users(id) on delete cascade,
    criteria jsonb not null default '{}'::jsonb,
    overall boolean not null,
    note text not null default '' check (length(note) <= 2000),
    seconds integer check (seconds >= 0),
    created_at timestamptz not null default now(),
    unique (item_id, labeller_id)
);

create table calibrations (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    judge_ref text not null,
    n integer not null,
    agreement numeric(6, 4),
    kappa numeric(6, 4),
    false_pass numeric(6, 4),
    intervals jsonb not null default '{}'::jsonb,
    per_criterion jsonb not null default '{}'::jsonb,
    human_kappa numeric(6, 4),
    status text not null check (status in ('provisional', 'calibrated', 'failed')),
    computed_at timestamptz not null default now()
);
create index calibrations_judge on calibrations(company_id, judge_ref, computed_at desc);

create table arena_pools (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    project_id uuid references projects(id) on delete cascade,
    subject_kind text not null check (subject_kind in ('prompt', 'scenario', 'shot')),
    subject_ref text not null,
    title text not null check (length(title) between 1 and 200),
    status text not null default 'open' check (status in ('preparing', 'open', 'closed')),
    source text not null check (source in ('eval_run', 'online_run', 'take_pair')),
    source_ref text not null,
    stats jsonb not null default '{}'::jsonb,
    created_by uuid references users(id) on delete set null,
    created_at timestamptz not null default now(),
    closed_at timestamptz
);
create index arena_pools_company on arena_pools(company_id, created_at desc);

create table arena_contenders (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    pool_id uuid not null references arena_pools(id) on delete cascade,
    ref_kind text not null check (ref_kind in ('prompt_version', 'model', 'take', 'variant')),
    ref_id text not null,
    display_name text not null,
    unique (pool_id, ref_kind, ref_id)
);

create table arena_battles (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    pool_id uuid not null references arena_pools(id) on delete cascade,
    input_ref jsonb not null default '{}'::jsonb,
    a_contender_id uuid not null references arena_contenders(id) on delete cascade,
    b_contender_id uuid not null references arena_contenders(id) on delete cascade,
    a_output jsonb not null,
    b_output jsonb not null,
    a_media_id uuid references assets(id) on delete set null,
    b_media_id uuid references assets(id) on delete set null,
    source_ref text not null default '',
    created_at timestamptz not null default now(),
    check (a_contender_id <> b_contender_id)
);
create index arena_battles_pool on arena_battles(pool_id);

create table arena_votes (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    battle_id uuid not null references arena_battles(id) on delete cascade,
    voter_id uuid not null references users(id) on delete cascade,
    shown_left text not null check (shown_left in ('a', 'b')),
    choice text not null check (choice in ('a', 'b', 'skip', 'both_bad')),
    reason_code text check (length(reason_code) between 1 and 80),
    note text not null default '' check (length(note) <= 2000),
    seconds integer check (seconds >= 0),
    created_at timestamptz not null default now(),
    unique (battle_id, voter_id),
    check (choice <> 'both_bad' or reason_code is not null)
);
create index arena_votes_battle on arena_votes(battle_id);

create table arena_ratings (
    company_id uuid not null references companies(id) on delete cascade,
    pool_id uuid not null references arena_pools(id) on delete cascade,
    contender_id uuid not null references arena_contenders(id) on delete cascade,
    rating numeric(10, 2) not null,
    ci_low numeric(10, 2) not null,
    ci_high numeric(10, 2) not null,
    wins integer not null default 0,
    losses integer not null default 0,
    both_bad integer not null default 0,
    votes integer not null default 0,
    computed_at timestamptz not null default now(),
    primary key (pool_id, contender_id)
);

-- "Both bad" votes as rejection-cluster evidence: one row per vote and per distinct prompt key of its two
-- outputs. security_invoker, so the caller's row-level security applies (learning-loop's clusters read it).
create view arena_cluster_votes with (security_invoker = true) as
select v.company_id, v.id as vote_id, v.battle_id, p.id as pool_id, p.project_id, v.reason_code, x.prompt_key,
       v.voter_id, v.note, v.created_at
from arena_votes v
join arena_battles b on b.id = v.battle_id
join arena_pools p on p.id = b.pool_id
cross join lateral (select distinct k from (values (b.a_output->>'prompt_key'), (b.b_output->>'prompt_key')) t(k)
                    where k is not null) x(prompt_key)
where v.choice = 'both_bad';
""")
    for t in TENANT:
        op.execute(f"""
alter table {t} enable row level security;
create policy tenant_isolation on {t} using (company_id = {COMPANY}) with check (company_id = {COMPANY});
""")
    op.execute(f"""
grant select, insert, update on eval_monitors, eval_settings, company_judges, label_tasks, calibrations,
    arena_pools, arena_contenders, arena_battles to {APP_ROLE};
grant select, insert, update, delete on arena_ratings to {APP_ROLE};
grant select, insert on label_items, labels, arena_votes to {APP_ROLE};
grant select on arena_cluster_votes to {APP_ROLE};
""")


def downgrade() -> None:
    op.execute("""
drop view if exists arena_cluster_votes;
drop table if exists arena_ratings;
drop table if exists arena_votes;
drop table if exists arena_battles;
drop table if exists arena_contenders;
drop table if exists arena_pools;
drop table if exists calibrations;
drop table if exists labels;
drop table if exists label_items;
drop table if exists label_tasks;
drop table if exists company_judges;
drop table if exists eval_settings;
delete from eval_results where variant not in ('candidate', 'live');
alter table eval_results drop constraint if exists eval_results_variant_key;
alter table eval_results add constraint eval_results_variant_check check (variant in ('candidate', 'live'));
delete from eval_runs where candidate_version_id is null or live_version_id is null;
update eval_runs set status = 'cancelled' where status = 'stopped';
alter table eval_runs drop constraint if exists eval_runs_status_check;
alter table eval_runs add constraint eval_runs_status_check
    check (status in ('queued', 'running', 'done', 'failed', 'cancelled'));
drop index if exists eval_runs_monitor;
alter table eval_runs drop column if exists stopped_reason, drop column if exists monitor_id,
    drop column if exists variants, drop column if exists mode,
    alter column candidate_version_id set not null, alter column live_version_id set not null;
drop table if exists eval_monitors;
""")

# SPDX-License-Identifier: AGPL-3.0-or-later
"""review-and-approval part 1: verdicts, flags, marks, gate rules, comments, client review, auto checks

Revision ID: 0008_1
Revises: 0009_1
Create Date: 2026-12-11

Every table is a tenant table (company_id + the foundations RLS policy) and carries project_id.
Reviewable outputs are referenced as (subject_kind, subject_id) with no foreign key to the output's
own table: keyframes exist now, takes arrive with takes-and-edits, and later kinds (timeline renders)
register a resolver in code (`studio.review.subjects`).

Verdicts are append-only for the app role (select, insert). Client links and link sessions store only
the sha256 of their tokens; a token is resolved before the company is known through the SECURITY
DEFINER functions `client_link_by_token_hash(hash)` and `client_link_session_by_hash(hash)`, which return
the one row the hash names (holding the token is the authorisation).
"""
from alembic import op

from studio.config import APP_ROLE

revision = "0008_1"
down_revision = "0009_1"
branch_labels = None
depends_on = None

COMPANY = "nullif(current_setting('app.company_id', true), '')::uuid"
TENANT = ("review_verdicts", "review_flags", "review_marks", "review_gate_rules", "review_comments",
          "client_deliverables", "client_rounds", "client_links", "client_link_sessions", "auto_checks",
          "project_review_settings")
KINDS = "subject_kind in ('keyframe', 'take', 'render')"
REASONS = ("'looks_at_lens', 'wrong_outfit', 'duplicate_props', 'face_morph', 'wrong_scale', 'continuity', "
           "'other'")


def upgrade() -> None:
    op.execute(f"""
create table review_verdicts (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null,
    project_id uuid not null,
    subject_kind text not null check ({KINDS}),
    subject_id uuid not null,
    verdict text not null check (verdict in ('approved', 'rejected')),
    reason_code text check (reason_code in ({REASONS})),
    note text not null default '',
    by_user_id uuid references users(id) on delete set null,
    via text not null default 'app',
    supersedes_id uuid,
    created_at timestamptz not null default clock_timestamp(),
    unique (company_id, id),
    check (verdict = 'approved' or reason_code is not null),
    check (reason_code is distinct from 'other' or length(btrim(note)) > 0),
    foreign key (company_id, project_id) references projects(company_id, id) on delete cascade,
    foreign key (company_id, supersedes_id) references review_verdicts(company_id, id)
);
create index review_verdicts_subject on review_verdicts(company_id, subject_kind, subject_id, created_at desc);
create index review_verdicts_project on review_verdicts(company_id, project_id, created_at desc);

create table review_flags (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null,
    project_id uuid not null,
    verdict_id uuid not null,
    subject_kind text not null check ({KINDS}),
    subject_id uuid not null,
    shot_id uuid,
    reason_code text not null check (reason_code in ({REASONS})),
    note text not null default '',
    by_user_id uuid references users(id) on delete set null,
    lineage jsonb not null default '{{}}'::jsonb,
    prompt_version_id uuid,
    model text,
    trace_id text,
    status text not null default 'open' check (status in ('open', 'clustered', 'resolved')),
    cluster_id uuid,
    created_at timestamptz not null default clock_timestamp(),
    unique (company_id, id),
    foreign key (company_id, project_id) references projects(company_id, id) on delete cascade,
    foreign key (company_id, verdict_id) references review_verdicts(company_id, id) on delete cascade,
    foreign key (company_id, shot_id) references shots(company_id, id) on delete set null (shot_id)
);
create index review_flags_project on review_flags(company_id, project_id, created_at desc);
create index review_flags_subject on review_flags(company_id, subject_kind, subject_id);

create table review_marks (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null,
    project_id uuid not null,
    subject_kind text not null check ({KINDS}),
    subject_id uuid not null,
    mark text not null default 'needs_look' check (mark in ('needs_look')),
    because_kind text not null,
    because_id uuid not null,
    because_verdict_id uuid,
    created_at timestamptz not null default clock_timestamp(),
    cleared_at timestamptz,
    unique (company_id, id),
    foreign key (company_id, project_id) references projects(company_id, id) on delete cascade
);
create index review_marks_subject on review_marks(company_id, subject_kind, subject_id) where cleared_at is null;
create index review_marks_because on review_marks(company_id, because_kind, because_id) where cleared_at is null;

create table review_gate_rules (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null,
    project_id uuid not null,
    gate text not null check (gate in ('keyframe_before_animate')),
    enabled boolean not null default true,
    approver_user_id uuid references users(id) on delete set null,
    approver_role role,
    updated_by uuid references users(id) on delete set null,
    updated_at timestamptz not null default now(),
    unique (company_id, id),
    unique (company_id, project_id, gate),
    check (approver_user_id is null or approver_role is null),
    foreign key (company_id, project_id) references projects(company_id, id) on delete cascade
);

create table client_deliverables (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null,
    project_id uuid not null,
    title text not null check (length(btrim(title)) > 0),
    created_by uuid references users(id) on delete set null,
    current_round_id uuid,
    created_at timestamptz not null default clock_timestamp(),
    unique (company_id, id),
    foreign key (company_id, project_id) references projects(company_id, id) on delete cascade
);
create index client_deliverables_project on client_deliverables(company_id, project_id, created_at);

create table client_rounds (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null,
    project_id uuid not null,
    deliverable_id uuid not null,
    number int not null check (number >= 1),
    items jsonb not null default '[]'::jsonb,
    sent_by uuid references users(id) on delete set null,
    sent_at timestamptz not null default clock_timestamp(),
    closed_at timestamptz,
    decision text check (decision in ('approved', 'changes')),
    decided_by_name text,
    decided_by_session_id uuid,
    decided_at timestamptz,
    unique (company_id, id),
    unique (deliverable_id, number),
    foreign key (company_id, project_id) references projects(company_id, id) on delete cascade,
    foreign key (company_id, deliverable_id) references client_deliverables(company_id, id) on delete cascade
);
alter table client_deliverables add constraint client_deliverables_current_round_fk
    foreign key (company_id, current_round_id) references client_rounds(company_id, id)
    on delete set null (current_round_id);

create table client_links (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null,
    project_id uuid not null,
    deliverable_id uuid not null,
    token_hash bytea not null unique,
    expires_at timestamptz not null,
    revoked_at timestamptz,
    revoked_by uuid references users(id) on delete set null,
    created_by uuid references users(id) on delete set null,
    created_at timestamptz not null default clock_timestamp(),
    unique (company_id, id),
    foreign key (company_id, project_id) references projects(company_id, id) on delete cascade,
    foreign key (company_id, deliverable_id) references client_deliverables(company_id, id) on delete cascade
);

create table client_link_sessions (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null,
    project_id uuid not null,
    link_id uuid not null,
    display_name text not null check (length(btrim(display_name)) > 0),
    session_hash bytea not null unique,
    created_at timestamptz not null default clock_timestamp(),
    last_seen_at timestamptz not null default clock_timestamp(),
    unique (company_id, id),
    foreign key (company_id, project_id) references projects(company_id, id) on delete cascade,
    foreign key (company_id, link_id) references client_links(company_id, id) on delete cascade
);

create table review_comments (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null,
    project_id uuid not null,
    subject_kind text not null check ({KINDS}),
    subject_id uuid not null,
    frame int check (frame >= 0),
    x real check (x between 0 and 1),
    y real check (y between 0 and 1),
    body text not null check (length(btrim(body)) > 0),
    drawing jsonb,
    parent_id uuid,
    author_user_id uuid references users(id) on delete set null,
    author_link_session_id uuid,
    author_name text,
    client_round_id uuid,
    resolved_at timestamptz,
    resolved_by uuid references users(id) on delete set null,
    task_id uuid references tasks(id) on delete set null,
    edited_at timestamptz,
    created_at timestamptz not null default clock_timestamp(),
    unique (company_id, id),
    check ((x is null) = (y is null)),
    check (author_user_id is not null or author_link_session_id is not null),
    foreign key (company_id, project_id) references projects(company_id, id) on delete cascade,
    foreign key (company_id, parent_id) references review_comments(company_id, id) on delete cascade,
    foreign key (company_id, author_link_session_id) references client_link_sessions(company_id, id)
        on delete set null (author_link_session_id),
    foreign key (company_id, client_round_id) references client_rounds(company_id, id) on delete cascade
);
create index review_comments_subject on review_comments(company_id, subject_kind, subject_id, created_at);

create table auto_checks (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null,
    project_id uuid not null,
    subject_kind text not null check ({KINDS}),
    subject_id uuid not null,
    status text not null default 'queued' check (status in ('queued', 'running', 'done', 'failed')),
    rubric_key text not null,
    rubric_version int not null,
    judge_model text,
    score real,
    passed boolean,
    criteria jsonb not null default '[]'::jsonb,
    usable_spans jsonb not null default '[]'::jsonb,
    notes text,
    grid_asset_id uuid references assets(id) on delete set null,
    error text,
    job_id uuid,
    trace_id text,
    requested_by uuid references users(id) on delete set null,
    created_at timestamptz not null default clock_timestamp(),
    updated_at timestamptz not null default clock_timestamp(),
    unique (company_id, id),
    foreign key (company_id, project_id) references projects(company_id, id) on delete cascade
);
create index auto_checks_subject on auto_checks(company_id, subject_kind, subject_id, created_at desc);

create table project_review_settings (
    project_id uuid primary key,
    company_id uuid not null,
    autocheck_enabled boolean not null default true,
    grid_frames int not null default 9 check (grid_frames between 4 and 25),
    updated_by uuid references users(id) on delete set null,
    updated_at timestamptz not null default now(),
    foreign key (company_id, project_id) references projects(company_id, id) on delete cascade
);
""")
    for t in TENANT:
        op.execute(f"""
alter table {t} enable row level security;
create policy tenant_isolation on {t} using (company_id = {COMPANY}) with check (company_id = {COMPANY});
""")
    op.execute(f"""
create function client_link_by_token_hash(h bytea)
    returns table (id uuid, company_id uuid)
    language sql stable security definer set search_path = public, pg_temp
as $$ select id, company_id from client_links where token_hash = h $$;

create function client_link_session_by_hash(h bytea)
    returns table (id uuid, company_id uuid)
    language sql stable security definer set search_path = public, pg_temp
as $$ select id, company_id from client_link_sessions where session_hash = h $$;

revoke all on function client_link_by_token_hash(bytea) from public;
revoke all on function client_link_session_by_hash(bytea) from public;
grant execute on function client_link_by_token_hash(bytea) to {APP_ROLE};
grant execute on function client_link_session_by_hash(bytea) to {APP_ROLE};

grant select, insert on review_verdicts to {APP_ROLE};
grant select, insert, update on review_flags, review_marks, review_gate_rules, review_comments,
    client_deliverables, client_rounds, client_links, client_link_sessions, auto_checks,
    project_review_settings to {APP_ROLE};
""")


def downgrade() -> None:
    op.execute("""
drop function if exists client_link_session_by_hash(bytea);
drop function if exists client_link_by_token_hash(bytea);
drop table if exists project_review_settings;
drop table if exists auto_checks;
drop table if exists review_comments;
drop table if exists client_link_sessions;
drop table if exists client_links;
alter table if exists client_deliverables drop constraint if exists client_deliverables_current_round_fk;
drop table if exists client_rounds;
drop table if exists client_deliverables;
drop table if exists review_gate_rules;
drop table if exists review_marks;
drop table if exists review_flags;
drop table if exists review_verdicts;
""")

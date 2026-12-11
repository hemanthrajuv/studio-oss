# SPDX-License-Identifier: AGPL-3.0-or-later
"""development-stages part 1: the versioned-document engine and writing settings

Revision ID: 0004_1
Revises: 0003_3
Create Date: 2026-12-10

Versions are append-only: the app role may insert and read `work_versions` but update only its
`name` column, and has no DELETE on any of these tables. Approvals are a history (`ended_at` closes
one). Rendered prompts are stored once per company in `prompt_snapshots`.
"""
from alembic import op

from studio.config import APP_ROLE

revision = "0004_1"
down_revision = "0003_3"
branch_labels = None
depends_on = None

COMPANY = "nullif(current_setting('app.company_id', true), '')::uuid"
TABLES = ["writing_settings", "work_items", "work_versions", "item_approvals", "version_notes",
          "prompt_snapshots"]


def upgrade() -> None:
    op.execute("""
create table writing_settings (
    project_id uuid primary key,
    company_id uuid not null,
    entry text not null check (entry in ('idea', 'script')),
    idea_text text,
    brief text not null default '',
    script_round int not null default 0 check (script_round >= 0),
    started_by uuid references users(id) on delete set null,
    started_at timestamptz not null default now(),
    foreign key (company_id, project_id) references projects(company_id, id) on delete cascade
);

create table work_items (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null,
    project_id uuid not null,
    kind text not null check (length(kind) between 1 and 40),
    key text not null default '',
    title text not null,
    upstream_item_id uuid references work_items(id) on delete set null,
    approved_version_id uuid,
    created_at timestamptz not null default now(),
    unique (project_id, kind, key),
    unique (company_id, id),
    foreign key (company_id, project_id) references projects(company_id, id) on delete cascade
);

create table work_versions (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null,
    item_id uuid not null,
    project_id uuid not null,
    n int not null check (n >= 1),
    round int check (round >= 1),
    role text not null check (role in ('draft', 'revision', 'hand', 'pasted', 'imported')),
    name text check (name is null or length(name) between 1 and 200),
    body text not null,
    changes text not null default '',
    data jsonb,
    by_user_id uuid references users(id) on delete set null,
    by_model boolean not null default false,
    based_on jsonb not null default '{}'::jsonb,
    lineage jsonb not null default '{}'::jsonb,
    colour text,
    created_at timestamptz not null default clock_timestamp(),
    unique (item_id, n),
    unique (company_id, id),
    foreign key (company_id, item_id) references work_items(company_id, id) on delete cascade,
    foreign key (company_id, project_id) references projects(company_id, id) on delete cascade
);
create index work_versions_project on work_versions(company_id, project_id, created_at);

alter table work_items add foreign key (company_id, approved_version_id)
    references work_versions(company_id, id);

create table item_approvals (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null,
    item_id uuid not null,
    version_id uuid not null,
    approved_by uuid references users(id) on delete set null,
    approved_at timestamptz not null default clock_timestamp(),
    ended_at timestamptz,
    ended_by uuid references users(id) on delete set null,
    foreign key (company_id, item_id) references work_items(company_id, id) on delete cascade,
    foreign key (company_id, version_id) references work_versions(company_id, id) on delete cascade
);
create index item_approvals_item on item_approvals(company_id, item_id, approved_at desc);
create unique index item_approvals_current on item_approvals(item_id) where ended_at is null;

create table version_notes (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null,
    version_id uuid not null,
    text text not null check (length(btrim(text)) > 0),
    quote text,
    line_from int,
    line_to int,
    by uuid references users(id) on delete set null,
    at timestamptz not null default clock_timestamp(),
    done_by_version_id uuid,
    done_at timestamptz,
    foreign key (company_id, version_id) references work_versions(company_id, id) on delete cascade,
    foreign key (company_id, done_by_version_id) references work_versions(company_id, id)
);
create index version_notes_version on version_notes(company_id, version_id, at);

create table prompt_snapshots (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    sha256 text not null,
    system text not null,
    task text not null,
    created_at timestamptz not null default now(),
    unique (company_id, sha256)
);
""")
    for t in TABLES:
        op.execute(f"alter table {t} enable row level security")
        op.execute(f"create policy tenant_isolation on {t} "
                   f"using (company_id = {COMPANY}) with check (company_id = {COMPANY})")
    op.execute(f"""
grant select, insert, update on writing_settings, work_items, item_approvals, version_notes to {APP_ROLE};
grant select, insert on work_versions, prompt_snapshots to {APP_ROLE};
grant update (name) on work_versions to {APP_ROLE};
""")


def downgrade() -> None:
    op.execute("alter table if exists work_items drop constraint if exists work_items_company_id_approved_version_id_fkey")
    op.execute("drop table if exists prompt_snapshots, version_notes, item_approvals, work_versions, "
               "work_items, writing_settings cascade")

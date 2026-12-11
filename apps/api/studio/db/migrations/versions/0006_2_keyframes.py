# SPDX-License-Identifier: AGPL-3.0-or-later
"""generation-core part 2: keyframes and shot references

Revision ID: 0006_2
Revises: 0003_5
Create Date: 2026-12-11

Both tables point at preproduction's shots and locks, so they follow that change's migration (0005_1).
Tenant tables with row-level security. A keyframe row is never deleted by the app (lineage is kept);
shot references are working state and may be removed. `shots.chosen_keyframe_id` gets its foreign key
here (set null if the keyframe were ever removed by the owner role).
"""
from alembic import op

from studio.config import APP_ROLE

revision = "0006_2"
down_revision = "0003_5"
branch_labels = None
depends_on = None

COMPANY = "nullif(current_setting('app.company_id', true), '')::uuid"
TENANT = ("keyframes", "shot_references")


def upgrade() -> None:
    op.execute("""
create table keyframes (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null,
    project_id uuid not null,
    shot_id uuid,
    lock_test_id uuid references lock_tests(id) on delete cascade,
    n int not null default 1 check (n >= 1),
    tier text not null default 'draft' check (tier in ('draft', 'final')),
    relation text not null default 'new' check (relation in ('new', 'reroll', 'final', 'edit', 'last_frame')),
    parent_id uuid,
    state text not null default 'queued' check (state in ('queued', 'running', 'ready', 'failed', 'cancelled')),
    media_id uuid references assets(id) on delete set null,
    prompt_typed text not null default '',
    prompt_sent text not null default '',
    prompt_parts jsonb not null default '[]'::jsonb,
    chips jsonb not null default '[]'::jsonb,
    "references" jsonb not null default '[]'::jsonb,
    lock_versions jsonb not null default '{}'::jsonb,
    model_id text not null,
    provider_id text not null,
    seed bigint,
    settings jsonb not null default '{}'::jsonb,
    quote_id uuid references quotes(id) on delete set null,
    run_id uuid references generation_runs(id) on delete set null,
    licence_ack jsonb,
    prompt_version_id uuid,
    needs_look boolean not null default false,
    needs_look_reasons jsonb not null default '[]'::jsonb,
    error text,
    created_by uuid references users(id) on delete set null,
    created_at timestamptz not null default clock_timestamp(),
    unique (company_id, id),
    check (shot_id is not null or lock_test_id is not null),
    foreign key (company_id, project_id) references projects(company_id, id) on delete cascade,
    foreign key (company_id, shot_id) references shots(company_id, id) on delete cascade,
    foreign key (company_id, parent_id) references keyframes(company_id, id)
);
create index keyframes_shot on keyframes(company_id, shot_id, created_at);
create index keyframes_project on keyframes(company_id, project_id, created_at);

alter table shots add constraint shots_chosen_keyframe_fk
    foreign key (chosen_keyframe_id) references keyframes(id) on delete set null;

create table shot_references (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null,
    shot_id uuid not null,
    source_kind text not null check (source_kind in ('lock_plate', 'asset_picture', 'pinned', 'keyframe', 'upload')),
    reference_id uuid,
    lock_id uuid,
    keyframe_id uuid,
    media_id uuid not null references assets(id) on delete cascade,
    subject_asset_id uuid,
    role text not null default 'style'
        check (role in ('identity', 'wardrobe', 'location', 'prop', 'style', 'composition', 'start_frame')),
    note text not null default '',
    position int not null default 0,
    phash bigint,
    origin text not null default 'you' check (origin in ('seeded', 'you')),
    created_by uuid references users(id) on delete set null,
    created_at timestamptz not null default clock_timestamp(),
    unique (company_id, id),
    foreign key (company_id, shot_id) references shots(company_id, id) on delete cascade,
    foreign key (company_id, reference_id) references reference_images(company_id, id) on delete cascade,
    foreign key (company_id, lock_id) references character_locks(company_id, id) on delete cascade,
    foreign key (company_id, keyframe_id) references keyframes(company_id, id) on delete cascade,
    foreign key (company_id, subject_asset_id) references library_assets(company_id, id) on delete set null (subject_asset_id)
);
create index shot_references_shot on shot_references(company_id, shot_id, position);
""")
    for t in TENANT:
        op.execute(f"""
alter table {t} enable row level security;
create policy tenant_isolation on {t} using (company_id = {COMPANY}) with check (company_id = {COMPANY});
""")
    op.execute(f"""
grant select, insert, update on keyframes to {APP_ROLE};
grant select, insert, update, delete on shot_references to {APP_ROLE};
""")


def downgrade() -> None:
    op.execute("""
alter table shots drop constraint if exists shots_chosen_keyframe_fk;
update shots set chosen_keyframe_id = null where chosen_keyframe_id is not null;
drop table if exists shot_references;
drop table if exists keyframes;
""")

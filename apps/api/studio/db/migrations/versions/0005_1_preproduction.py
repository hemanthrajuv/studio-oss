# SPDX-License-Identifier: AGPL-3.0-or-later
"""preproduction-and-references part 1: breakdown elements, library assets and locks, shots, music
tracks, references and research runs

Revision ID: 0005_1
Revises: 0003_4
Create Date: 2026-12-10

Every table carries company_id with row-level security. Append-only history: the app role may insert
and read `shot_revisions` but not change them; `character_locks` rows are insert-only except their
state; nothing here is deleted by the app except reference links and project asset uses.
The reference pictures table is `reference_images` ("references" is an SQL keyword).
The project's beat grid is two columns on `projects` (`beat_grid_track_id`, `beat_offset_s`).
"""
from alembic import op

from studio.config import APP_ROLE

revision = "0005_1"
down_revision = "0003_4"
branch_labels = None
depends_on = None

COMPANY = "nullif(current_setting('app.company_id', true), '')::uuid"
TABLES = ["library_assets", "project_assets", "breakdown_elements", "character_locks", "lock_tests",
          "shots", "shot_revisions", "music_tracks", "research_runs", "reference_images",
          "reference_links"]


def upgrade() -> None:
    op.execute("""
create table library_assets (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    project_id uuid,
    kind text not null check (kind in ('character', 'location', 'prop')),
    name text not null check (length(btrim(name)) between 1 and 200),
    state text check (state is null or length(btrim(state)) between 1 and 100),
    base_asset_id uuid,
    tags text[] not null default '{}',
    card_item_id uuid,
    cover_media_id uuid references assets(id) on delete set null,
    created_by uuid references users(id) on delete set null,
    created_at timestamptz not null default clock_timestamp(),
    archived_at timestamptz,
    unique (company_id, id),
    check (state is null or base_asset_id is not null),
    foreign key (company_id, project_id) references projects(company_id, id) on delete cascade,
    foreign key (company_id, base_asset_id) references library_assets(company_id, id),
    foreign key (company_id, card_item_id) references work_items(company_id, id) on delete set null (card_item_id)
);
create unique index library_assets_name on library_assets(
    company_id, coalesce(project_id, '00000000-0000-0000-0000-000000000000'::uuid), kind, lower(btrim(name)),
    coalesce(lower(btrim(state)), ''));
create index library_assets_tags on library_assets using gin (tags);
create index library_assets_base on library_assets(company_id, base_asset_id);

create table project_assets (
    project_id uuid not null,
    asset_id uuid not null,
    company_id uuid not null,
    added_by uuid references users(id) on delete set null,
    added_at timestamptz not null default clock_timestamp(),
    primary key (project_id, asset_id),
    foreign key (company_id, project_id) references projects(company_id, id) on delete cascade,
    foreign key (company_id, asset_id) references library_assets(company_id, id) on delete cascade
);
create index project_assets_asset on project_assets(company_id, asset_id);

create table breakdown_elements (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null,
    project_id uuid not null,
    kind text not null check (kind in ('scene', 'beat', 'character', 'location', 'prop')),
    key text not null check (length(key) between 1 and 200),
    parent_key text,
    position int not null default 0,
    model_data jsonb not null default '{}'::jsonb,
    overrides jsonb not null default '{}'::jsonb,
    origin text not null default 'model' check (origin in ('model', 'you')),
    removed boolean not null default false,
    asset_id uuid,
    script_version_id uuid,
    line_start int check (line_start is null or line_start >= 1),
    line_end int,
    first_version int,
    last_version int,
    created_by uuid references users(id) on delete set null,
    created_at timestamptz not null default clock_timestamp(),
    updated_at timestamptz not null default clock_timestamp(),
    unique (project_id, kind, key),
    unique (company_id, id),
    check (line_end is null or line_end >= line_start),
    foreign key (company_id, project_id) references projects(company_id, id) on delete cascade,
    foreign key (company_id, asset_id) references library_assets(company_id, id) on delete set null (asset_id),
    foreign key (company_id, script_version_id) references work_versions(company_id, id)
);
create index breakdown_elements_project on breakdown_elements(company_id, project_id, kind, position);

create table character_locks (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null,
    asset_id uuid not null,
    n int not null check (n >= 1),
    descriptor text not null check (length(btrim(descriptor)) > 0),
    plate_media_id uuid references assets(id),
    based_on_card_version uuid,
    state text not null default 'testing' check (state in ('testing', 'held', 'failed', 'superseded')),
    held_at timestamptz,
    created_by uuid references users(id) on delete set null,
    created_at timestamptz not null default clock_timestamp(),
    unique (asset_id, n),
    unique (company_id, id),
    foreign key (company_id, asset_id) references library_assets(company_id, id) on delete cascade,
    foreign key (company_id, based_on_card_version) references work_versions(company_id, id)
);
create unique index character_locks_held on character_locks(asset_id) where state = 'held';

create table lock_tests (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null,
    lock_id uuid not null,
    idx int not null check (idx >= 1),
    purpose text not null,
    hint text not null default '',
    media_id uuid references assets(id),
    origin text not null default 'uploaded' check (origin in ('uploaded', 'generated')),
    verdict text not null default 'pending' check (verdict in ('pending', 'pass', 'fail')),
    note text,
    judged_by uuid references users(id) on delete set null,
    judged_at timestamptz,
    unique (lock_id, idx),
    foreign key (company_id, lock_id) references character_locks(company_id, id) on delete cascade
);

create table music_tracks (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null,
    project_id uuid not null,
    media_id uuid not null references assets(id),
    title text not null default '',
    state text not null default 'queued' check (state in ('queued', 'analysing', 'ready', 'failed')),
    job_id uuid references jobs(id) on delete set null,
    tempo_bpm numeric,
    time_signature text check (time_signature is null or time_signature in ('3/4', '4/4')),
    beats float8[],
    downbeats float8[],
    bar_count int,
    duration_s numeric,
    vocal_regions jsonb,
    vocal_method text check (vocal_method is null or vocal_method in ('stem', 'estimate')),
    analysed_with jsonb,
    error text,
    created_by uuid references users(id) on delete set null,
    created_at timestamptz not null default clock_timestamp(),
    unique (company_id, id),
    foreign key (company_id, project_id) references projects(company_id, id) on delete cascade
);
create index music_tracks_project on music_tracks(company_id, project_id, created_at);

alter table projects add column beat_grid_track_id uuid references music_tracks(id) on delete set null;
alter table projects add column beat_offset_s numeric not null default 0 check (beat_offset_s >= 0);

create table shots (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null,
    project_id uuid not null,
    scene_element_id uuid,
    beat_key text,
    code text not null check (length(code) between 1 and 40),
    position int not null default 0,
    size text,
    angle text,
    lens_mm numeric check (lens_mm is null or lens_mm > 0),
    move text,
    light text,
    seconds numeric not null default 3 check (seconds > 0),
    action text not null default '',
    keyframe_prompt text not null default '',
    motion_prompt text not null default '',
    keyframe_origin text not null default 'new' check (keyframe_origin in ('new', 'previous_last_frame')),
    transition_in text,
    transition_out text,
    screen_direction text not null default 'neutral' check (screen_direction in ('ltr', 'rtl', 'neutral')),
    has_text boolean not null default false,
    pair_type text not null default 'take_whole' check (pair_type in ('cut_inside', 'take_whole')),
    keep_length boolean not null default false,
    complexity numeric,
    complexity_band text check (complexity_band is null or complexity_band in ('simple', 'medium', 'hard')),
    complexity_factors jsonb not null default '{}'::jsonb,
    source_card_version uuid,
    needs_look boolean not null default false,
    board_frame_media_id uuid references assets(id) on delete set null,
    chosen_keyframe_id uuid,
    chosen_take_id uuid,
    created_by uuid references users(id) on delete set null,
    created_at timestamptz not null default clock_timestamp(),
    updated_at timestamptz not null default clock_timestamp(),
    archived_at timestamptz,
    unique (project_id, code),
    unique (company_id, id),
    foreign key (company_id, project_id) references projects(company_id, id) on delete cascade,
    foreign key (company_id, scene_element_id) references breakdown_elements(company_id, id),
    foreign key (company_id, source_card_version) references work_versions(company_id, id)
);
create index shots_project on shots(company_id, project_id, scene_element_id, position);

create table shot_revisions (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null,
    shot_id uuid not null,
    at timestamptz not null default clock_timestamp(),
    by uuid references users(id) on delete set null,
    reason text not null check (reason in ('create', 'edit', 'split', 'reorder', 'snap', 'undo_snap',
                                           'accept_plan', 'dismiss_plan', 'archive', 'board_frame')),
    before jsonb not null default '{}'::jsonb,
    after jsonb not null default '{}'::jsonb,
    snap_batch_id uuid,
    foreign key (company_id, shot_id) references shots(company_id, id) on delete cascade
);
create index shot_revisions_shot on shot_revisions(company_id, shot_id, at);
create index shot_revisions_snap on shot_revisions(company_id, snap_batch_id) where snap_batch_id is not null;

create table research_runs (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null,
    project_id uuid not null,
    asset_id uuid not null,
    steer text not null default '',
    job_id uuid references jobs(id) on delete set null,
    state text not null default 'queued' check (state in ('queued', 'running', 'done', 'failed')),
    proposed int not null default 0,
    refused jsonb not null default '[]'::jsonb,
    error text,
    created_by uuid references users(id) on delete set null,
    created_at timestamptz not null default clock_timestamp(),
    finished_at timestamptz,
    unique (company_id, id),
    foreign key (company_id, project_id) references projects(company_id, id) on delete cascade,
    foreign key (company_id, asset_id) references library_assets(company_id, id) on delete cascade
);
create unique index research_runs_one_running on research_runs(asset_id) where state in ('queued', 'running');

create table reference_images (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null,
    project_id uuid not null,
    media_id uuid references assets(id),
    status text not null default 'proposed' check (status in ('proposed', 'kept', 'skipped')),
    origin text not null check (origin in ('research', 'upload', 'paste', 'link')),
    source_page_url text,
    image_url text,
    title text not null default '',
    take text not null default '',
    note text not null default '',
    tags text[] not null default '{}',
    research_run_id uuid,
    phash bigint,
    created_by uuid references users(id) on delete set null,
    created_at timestamptz not null default clock_timestamp(),
    updated_at timestamptz not null default clock_timestamp(),
    unique (company_id, id),
    foreign key (company_id, project_id) references projects(company_id, id) on delete cascade,
    foreign key (company_id, research_run_id) references research_runs(company_id, id)
);
create index reference_images_project on reference_images(company_id, project_id, status, created_at);

create table reference_links (
    reference_id uuid not null,
    company_id uuid not null,
    target_kind text not null check (target_kind in ('asset', 'shot')),
    target_id uuid not null,
    created_by uuid references users(id) on delete set null,
    created_at timestamptz not null default clock_timestamp(),
    primary key (reference_id, target_kind, target_id),
    foreign key (company_id, reference_id) references reference_images(company_id, id) on delete cascade
);
create index reference_links_target on reference_links(company_id, target_kind, target_id);
""")
    for t in TABLES:
        op.execute(f"alter table {t} enable row level security")
        op.execute(f"create policy tenant_isolation on {t} "
                   f"using (company_id = {COMPANY}) with check (company_id = {COMPANY})")
    op.execute(f"""
grant select, insert, update on library_assets, breakdown_elements, lock_tests, shots, music_tracks,
    research_runs, reference_images to {APP_ROLE};
grant select, insert, delete on project_assets, reference_links to {APP_ROLE};
grant select, insert on character_locks, shot_revisions to {APP_ROLE};
grant update (state, held_at) on character_locks to {APP_ROLE};
""")


def downgrade() -> None:
    op.execute("alter table projects drop column if exists beat_offset_s")
    op.execute("alter table projects drop column if exists beat_grid_track_id")
    op.execute("drop table if exists reference_links, reference_images, research_runs, shot_revisions, "
               "shots, music_tracks, lock_tests, character_locks, breakdown_elements, project_assets, "
               "library_assets cascade")

# SPDX-License-Identifier: AGPL-3.0-or-later
"""development-stages part 5: read aloud (users.read_speed, tts_cache)

Revision ID: 0004_5
Revises: 0004_1
Create Date: 2026-12-10

`users.read_speed` is the person's last chosen reading speed (0.5-2x), the same on every device.
`tts_cache` maps (company, sha256 of voice key + exact text) to the asset holding the voiced WAV, so an
unchanged paragraph is never voiced twice. Job events gain the kind `voiced` ({index, url, cached}),
one per paragraph of a reading.
"""
from alembic import op

from studio.config import APP_ROLE

revision = "0004_5"
down_revision = "0004_1"
branch_labels = None
depends_on = None

COMPANY = "nullif(current_setting('app.company_id', true), '')::uuid"


def upgrade() -> None:
    op.execute(f"""
alter table users add column read_speed numeric(3, 2) not null default 1.0
    check (read_speed >= 0.5 and read_speed <= 2.0);

create table tts_cache (
    company_id uuid not null references companies(id) on delete cascade,
    key text not null,
    voice text not null,
    asset_id uuid not null references assets(id) on delete cascade,
    chars integer not null,
    seconds numeric(10, 3) not null,
    created_at timestamptz not null default now(),
    primary key (company_id, key)
);
create index tts_cache_asset on tts_cache(asset_id);
alter table tts_cache enable row level security;
create policy tenant_isolation on tts_cache
    using (company_id = {COMPANY}) with check (company_id = {COMPANY});
grant select, insert, delete on tts_cache to {APP_ROLE};

alter table job_events drop constraint job_events_kind_check;
alter table job_events add constraint job_events_kind_check
    check (kind in ('progress', 'state', 'text', 'voiced'));
""")


def downgrade() -> None:
    op.execute("""
delete from job_events where kind = 'voiced';
alter table job_events drop constraint job_events_kind_check;
alter table job_events add constraint job_events_kind_check check (kind in ('progress', 'state', 'text'));
drop table if exists tts_cache;
alter table users drop column if exists read_speed;
""")

# SPDX-License-Identifier: AGPL-3.0-or-later
"""generation-core part 3: every shot-reference role the spec names

Revision ID: 0006_3
Revises: 0006_2
Create Date: 2026-12-11

0006_2's check on `shot_references.role` left out `light` and `pose`, two of the nine roles of the
shot-references spec (identity, wardrobe, location, prop, style, light, pose, composition, start frame).
"""
from alembic import op

revision = "0006_3"
down_revision = "0006_2"
branch_labels = None
depends_on = None

ALL = "('identity', 'wardrobe', 'location', 'prop', 'style', 'light', 'pose', 'composition', 'start_frame')"
BEFORE = "('identity', 'wardrobe', 'location', 'prop', 'style', 'composition', 'start_frame')"


def upgrade() -> None:
    op.execute("alter table shot_references drop constraint if exists shot_references_role_check")
    op.execute(f"alter table shot_references add constraint shot_references_role_check check (role in {ALL})")


def downgrade() -> None:
    op.execute("update shot_references set role = 'style' where role in ('light', 'pose')")
    op.execute("alter table shot_references drop constraint if exists shot_references_role_check")
    op.execute(f"alter table shot_references add constraint shot_references_role_check check (role in {BEFORE})")

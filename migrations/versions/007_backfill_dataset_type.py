"""Restore the discriminator on datasets that predate migration 006.

Revision ID: 007
Revises: 006
"""

import sqlalchemy as sa
from alembic import op

revision = "007"
down_revision = "006"
branch_labels = None
depends_on = None


def upgrade():
    datasets = sa.table("base_data_set", sa.column("type", sa.String(120)))
    op.execute(datasets.update().where(datasets.c.type == "").values(type="data_set"))


def downgrade():
    # Rows using the base identity remain readable by revision 006's schema.
    pass

"""Classify existing datasets and remove unused subtype tables.

Revision ID: 008
Revises: 007
"""

import sqlalchemy as sa
from alembic import op

revision = "008"
down_revision = "007"
branch_labels = None
depends_on = None


def upgrade():
    if not op.get_context().as_sql:
        connection = op.get_bind()
        for name in ("uvl_data_set", "car_data_set"):
            if connection.execute(sa.select(sa.literal(1)).select_from(sa.table(name)).limit(1)).first():
                raise RuntimeError(f"Cannot drop nonempty placeholder table {name}")

    datasets = sa.table("base_data_set", sa.column("type", sa.String(120)))
    op.execute(datasets.update().where(datasets.c.type == "data_set").values(type="uvl_data_set"))
    op.drop_table("uvl_data_set")
    op.drop_table("car_data_set")


def downgrade():
    op.create_table("uvl_data_set", sa.Column("uvl_test", sa.String(120)))
    op.create_table("car_data_set", sa.Column("car_test", sa.String(120)))

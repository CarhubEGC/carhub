"""Persist the original CSV for a car dataset.

Revision ID: 009
Revises: 008
"""

import sqlalchemy as sa
from alembic import op

revision = "009"
down_revision = "008"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "car_csv_file",
        sa.Column("dataset_id", sa.Integer(), sa.ForeignKey("base_data_set.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("checksum", sa.String(120), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False),
    )


def downgrade():
    op.drop_table("car_csv_file")

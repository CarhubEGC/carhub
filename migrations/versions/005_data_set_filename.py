"""Store dataset metadata edit history.

Revision ID: 005
Revises: 004
"""
import sqlalchemy as sa
from alembic import op


revision = "005"
down_revision = "004"
branch_labels = None
depends_on = None


def upgrade():
    op.alter_column(
            "fm_meta_data",
            column_name = "uvl_filename",
            new_column_name = "data_set_filename",
            existing_type = sa.String(length=120),
            existing_nullable = False
        )


def downgrade():
    op.alter_column(
            "fm_meta_data",
            column_name = "data_set_filename",
            new_column_name = "uvl_filename",
            existing_type = sa.String(length=120),
            existing_nullable = False
        )
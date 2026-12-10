"""Store dataset metadata edit history.

Revision ID: 006
Revises: 005
"""
import sqlalchemy as sa
from alembic import op


revision = "006"
down_revision = "005"
branch_labels = None
depends_on = None


def upgrade():
    op.rename_table(
        "data_set",
        "base_data_set"
    )
    op.add_column(
        "base_data_set",
        column=sa.Column("type", sa.String(120), nullable=False)
    )
    op.create_table(
        "uvl_data_set",
        sa.Column("uvl_test", sa.String(120))
    )
    op.create_table(
        "car_data_set",
        sa.Column("car_test", sa.String(120))
    )


def downgrade():
    op.drop_column(
        "base_data_set",
        column_name="type"
    )
    op.rename_table(
        "base_data_set",
        "data_set"
    )
    op.drop_table(
        "uvl_data_set"
    )
    op.drop_table(
        "car_data_set"
    )
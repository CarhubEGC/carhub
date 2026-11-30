"""Add dataset metadata version numbers.

Revision ID: 002
Revises: 001
"""
from alembic import op
import sqlalchemy as sa


revision = "002"
down_revision = "001"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "ds_meta_data",
        sa.Column("version_major", sa.Integer(), server_default="1", nullable=False),
    )
    op.add_column(
        "ds_meta_data",
        sa.Column("version_minor", sa.Integer(), server_default="0", nullable=False),
    )


def downgrade():
    op.drop_column("ds_meta_data", "version_minor")
    op.drop_column("ds_meta_data", "version_major")

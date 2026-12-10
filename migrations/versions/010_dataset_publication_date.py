"""Store the dataset publication date for Explore filters."""

import sqlalchemy as sa
from alembic import op

revision = "010"
down_revision = "009"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("ds_meta_data", sa.Column("publication_date", sa.Date(), nullable=True))


def downgrade():
    op.drop_column("ds_meta_data", "publication_date")

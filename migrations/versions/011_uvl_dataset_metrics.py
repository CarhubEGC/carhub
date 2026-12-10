"""Move UVL metrics from shared metadata onto UVL datasets."""

import sqlalchemy as sa
from alembic import op

revision = "011"
down_revision = "010"
branch_labels = None
depends_on = None

NAMING = {"fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s"}


def upgrade():
    with op.batch_alter_table("base_data_set") as batch:
        batch.add_column(sa.Column("uvl_metrics_id", sa.Integer(), nullable=True))
        batch.create_foreign_key("fk_base_data_set_uvl_metrics_id", "ds_metrics", ["uvl_metrics_id"], ["id"])
    op.execute("UPDATE base_data_set SET type = 'uvl_data_set' WHERE type = 'data_set'")
    op.execute(
        "UPDATE base_data_set SET uvl_metrics_id = "
        "(SELECT ds_metrics_id FROM ds_meta_data WHERE ds_meta_data.id = base_data_set.ds_meta_data_id) "
        "WHERE type = 'uvl_data_set'"
    )
    foreign_key = next(
        entry["name"]
        for entry in sa.inspect(op.get_bind()).get_foreign_keys("ds_meta_data")
        if entry["constrained_columns"] == ["ds_metrics_id"]
    )
    with op.batch_alter_table("ds_meta_data", naming_convention=NAMING) as batch:
        batch.drop_constraint(foreign_key or "fk_ds_meta_data_ds_metrics_id_ds_metrics", type_="foreignkey")
        batch.drop_column("ds_metrics_id")


def downgrade():
    with op.batch_alter_table("ds_meta_data") as batch:
        batch.add_column(sa.Column("ds_metrics_id", sa.Integer(), nullable=True))
        batch.create_foreign_key("fk_ds_meta_data_ds_metrics_id_ds_metrics", "ds_metrics", ["ds_metrics_id"], ["id"])
    op.execute(
        "UPDATE ds_meta_data SET ds_metrics_id = "
        "(SELECT uvl_metrics_id FROM base_data_set WHERE base_data_set.ds_meta_data_id = ds_meta_data.id)"
    )
    with op.batch_alter_table("base_data_set") as batch:
        batch.drop_constraint("fk_base_data_set_uvl_metrics_id", type_="foreignkey")
        batch.drop_column("uvl_metrics_id")

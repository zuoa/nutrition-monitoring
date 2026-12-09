"""Store how each sport callback's person_id is interpreted."""

import sqlalchemy as sa

from migrations.helpers import add_column_if_not_exists, drop_column_if_exists

revision = "20261209_0034"
down_revision = "20261209_0033"
branch_labels = None
depends_on = None


def upgrade():
    add_column_if_not_exists("sport_records", sa.Column("person_id_type", sa.String(32), nullable=False, server_default="student_no"))


def downgrade():
    drop_column_if_exists("sport_records", "person_id_type")

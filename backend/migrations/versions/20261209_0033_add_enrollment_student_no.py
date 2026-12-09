"""Store the original enrollment number independently of the current student number."""

import sqlalchemy as sa

from migrations.helpers import add_column_if_not_exists, create_index_if_not_exists, drop_column_if_exists, drop_index_if_exists

revision = "20261209_0033"
down_revision = "20261103_0032"
branch_labels = None
depends_on = None

INDEX_NAME = "ix_students_enrollment_student_no"


def upgrade():
    add_column_if_not_exists("students", sa.Column("enrollment_student_no", sa.String(64), nullable=True))
    create_index_if_not_exists(INDEX_NAME, "students", ["enrollment_student_no"], unique=True)


def downgrade():
    drop_index_if_exists(INDEX_NAME, table_name="students")
    drop_column_if_exists("students", "enrollment_student_no")

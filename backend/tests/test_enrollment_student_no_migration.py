import importlib.util
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect
from sqlalchemy.exc import IntegrityError


def test_enrollment_student_no_upgrade_preserves_existing_rows_and_is_idempotent():
    path = Path(__file__).resolve().parents[1] / "migrations/versions/20261209_0033_add_enrollment_student_no.py"
    spec = importlib.util.spec_from_file_location("enrollment_student_no_migration", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine = create_engine("sqlite:///:memory:")
    with engine.begin() as connection:
        connection.exec_driver_sql("CREATE TABLE students (id INTEGER PRIMARY KEY, student_no VARCHAR(64) NOT NULL)")
        connection.exec_driver_sql("INSERT INTO students VALUES (1, 'NEW1'), (2, '001234'), (3, 'NEW3')")
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
            migration.upgrade()  # bootstrap-db may already have created these schema objects.
            assert connection.exec_driver_sql("SELECT enrollment_student_no FROM students ORDER BY id").all() == [(None,), (None,), (None,)]
            connection.exec_driver_sql("UPDATE students SET enrollment_student_no = '001234' WHERE id = 1")
            with pytest.raises(IntegrityError):
                connection.exec_driver_sql("UPDATE students SET enrollment_student_no = '001234' WHERE id = 3")
            migration.downgrade()
        assert {column["name"] for column in inspect(connection).get_columns("students")} == {"id", "student_no"}
        assert connection.exec_driver_sql("SELECT student_no FROM students ORDER BY id").scalars().all() == ["NEW1", "001234", "NEW3"]
    engine.dispose()

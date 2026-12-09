"""Populate student measurements from the latest valid BMI sport results."""

import math

from app import db
from app.models.sport import SportRecord
from app.modules.students.models.student import Student


BMI_SPORT_TYPE = 10
MEASUREMENT_FIELDS = ("height", "weight")


def _positive_number(value):
    # Older stored JSON may predate callback validation. Never copy strings,
    # booleans, zero, or non-finite values into the student profile.
    try:
        if type(value) in (int, float) and math.isfinite(value) and value > 0:
            return float(value)
    except (OverflowError, ValueError):
        pass
    return None


def sync_student_measurements(student_nos=None):
    """Sync all students, or only the numbers in a BMI callback, without committing.

    Re-read persisted history so retries, corrected results and out-of-order
    callbacks use the same selection rules as the manual backfill. Each field
    independently uses the newest positive measurement; absent values preserve
    the existing profile. Equal event times are resolved by record id.
    """
    summary = {"matched": 0, "updated": 0, "unchanged": 0}
    records_query = (db.session.query(Student.id, SportRecord.raw_result)
                     .select_from(SportRecord).join(SportRecord.student)
                     .filter(SportRecord.sport_type == BMI_SPORT_TYPE))
    if student_nos is not None:
        student_nos = sorted(set(student_nos) - {""})
        if not student_nos:
            return summary
        affected = records_query.filter(SportRecord.person_id.in_(student_nos))
    else:
        affected = records_query

    # Lock affected students in order, then read all their BMI history. A
    # student's earlier results may use a different number type or value.
    students_query = Student.query.filter(Student.id.in_(affected.with_entities(Student.id).statement))
    students = {
        student.id: student
        for student in students_query.order_by(Student.id).populate_existing().with_for_update().all()
    }
    if not students:
        return summary

    latest = {}
    if student_nos is not None:
        records_query = records_query.filter(Student.id.in_(students))
    records = records_query.order_by(Student.id, SportRecord.start_time.desc(), SportRecord.id.desc()).yield_per(500)
    for student_id, raw_result in records:
        if student_id not in students or not isinstance(raw_result, dict):
            continue
        measurements = latest.setdefault(student_id, {})
        for field in MEASUREMENT_FIELDS:
            if field not in measurements:
                value = _positive_number(raw_result.get(field))
                if value is not None:
                    measurements[field] = value

    for student_id, measurements in latest.items():
        if not measurements:
            continue
        student = students[student_id]
        changed = False
        for field, value in measurements.items():
            if getattr(student, field) != value:
                setattr(student, field, value)
                changed = True
        summary["matched"] += 1
        summary["updated" if changed else "unchanged"] += 1
    return summary

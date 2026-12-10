from datetime import date, datetime, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
from flask import Flask

from app import db
from app.api.consumption_student_relink import bp
from app.models import (
    CapturedImage, ConsumptionRecord, MatchResult, MatchStatusEnum, NutritionLog,
    Report, ReportTypeEnum, RoleEnum, Student, TaskLog, User,
)
from app.tasks.nutrition import recompute_relinked_consumption
from app.utils.jwt_utils import generate_token


PREFIX = "/api/v1/consumption/student-relink"
DAY = date(2026, 9, 2)
SCOPE = {"date_from": DAY.isoformat(), "date_to": DAY.isoformat()}
ACCOUNT = "001234"
SHANGHAI = ZoneInfo("Asia/Shanghai")


@pytest.fixture
def setup_relink(tmp_path):
    app = Flask(__name__)
    app.config.update(
        TESTING=True,
        SQLALCHEMY_DATABASE_URI="sqlite:///:memory:",
        LOCAL_RUNTIME_CONFIG_PATH=str(tmp_path / "runtime.json"),
        APP_TIMEZONE="Asia/Shanghai",
        SECRET_KEY="fixture-secret-with-at-least-32-bytes",
        JWT_ALGORITHM="HS256",
        JWT_ACCESS_TOKEN_EXPIRES=timedelta(hours=1),
    )
    db.init_app(app)
    app.register_blueprint(bp, url_prefix=PREFIX)
    with app.app_context():
        db.create_all()
        admin = User(name="管理员", role=RoleEnum.admin)
        teacher = User(name="老师", role=RoleEnum.teacher)
        expected = Student(name="该流水的学生", student_no="20260801", enrollment_student_no=ACCOUNT)
        other = Student(name="当前使用旧号的学生", student_no=ACCOUNT)
        db.session.add_all([admin, teacher, expected, other])
        db.session.commit()
        headers = {"Authorization": f"Bearer {generate_token(admin.id, admin.role.value)}"}
        yield app.test_client(), headers, admin, teacher, expected, other
        db.session.remove()
        db.drop_all()


def add_record(transaction_id, **changes):
    defaults = {
        "transaction_id": transaction_id, "student_no": ACCOUNT, "source_system": "ztk_plus",
        "source_payload": {"AccNum": f" {ACCOUNT} ", "CardCode": "00987"},
        "transaction_time": datetime(2026, 9, 2, 12, tzinfo=SHANGHAI), "amount": 10,
    }
    record = ConsumptionRecord(**{**defaults, **changes})
    db.session.add(record)
    db.session.flush()
    return record


def preview(client, headers, scope=SCOPE):
    response = client.post(f"{PREFIX}/preview", headers=headers, json=scope)
    assert response.status_code == 200
    return response.json["data"]


def apply_preview(client, headers, token, **changes):
    return client.post(f"{PREFIX}/apply", headers=headers, json={**SCOPE, "preview_token": token, **changes})


def test_admin_access_and_date_limit(setup_relink):
    client, headers, _, teacher, _, _ = setup_relink
    teacher_headers = {"Authorization": f"Bearer {generate_token(teacher.id, teacher.role.value)}"}
    for method, route in (("POST", "preview"), ("POST", "apply"), ("POST", "batch"), ("GET", "jobs"), ("GET", "jobs/1"), ("POST", "jobs/1/retry")):
        assert client.open(f"{PREFIX}/{route}", method=method, headers=teacher_headers).status_code == 403
        assert client.open(f"{PREFIX}/{route}", method=method).status_code == 401
    response = client.post(f"{PREFIX}/preview", headers=headers, json={**SCOPE, "date_to": "2026-10-03"})
    assert response.status_code == 400
    assert client.post(f"{PREFIX}/batch", headers=headers, json={**SCOPE, "date_to": "2026-09-01"}).status_code == 400


def test_batch_corrects_all_verified_records_without_preview_or_per_record_selection(setup_relink):
    client, headers, admin, _, expected, other = setup_relink
    count = 20_001
    db.session.execute(db.insert(ConsumptionRecord), [
        {"transaction_id": f"conflict-{n}", "source_system": "ztk_plus", "student_no": "原始账号",
         "student_id": other.id, "source_payload": {"AccNum": ACCOUNT}, "amount": 10,
         "transaction_time": datetime(2026, 9, 2, 0, tzinfo=SHANGHAI)}
        for n in range(count)
    ])
    first = ConsumptionRecord.query.filter_by(transaction_id="conflict-0").one()
    image = CapturedImage(capture_date=DAY, channel_id="A", captured_at=first.transaction_time, image_path="/images/batch-fixture.jpg")
    db.session.add(image)
    db.session.flush()
    match = MatchResult(consumption_record_id=first.id, image_id=image.id, student_id=other.id, match_date=DAY,
                        status=MatchStatusEnum.confirmed, is_manual=True, confirmed_by=admin.id)
    db.session.add(match)
    fill = add_record("fill")
    untouched = [
        add_record("missing", student_id=other.id, source_payload={"CardCode": ACCOUNT}),
        add_record("unmatched", student_id=other.id, source_payload={"AccNum": "444"}),
        add_record("ambiguous", student_id=other.id, source_payload={"AccNum": ACCOUNT, "accnum": "888"}),
        add_record("next-day", student_id=other.id, transaction_time=datetime(2026, 9, 3, 0, tzinfo=SHANGHAI)),
        add_record("upload", student_id=other.id, source_system=None),
    ]
    db.session.commit()

    with patch.object(recompute_relinked_consumption, "delay") as dispatch:
        response = client.post(f"{PREFIX}/batch", headers=headers, json={**SCOPE, "date_from": "2026-07-01"})
    assert response.status_code == 200
    job = response.json["data"]
    assert job["status"] == "pending" and job["phase"] == "relink"
    dispatch.assert_called_once_with(job["id"])
    assert fill.student_id is None
    recompute_relinked_consumption.run(job["id"])
    recompute_relinked_consumption.run(job["id"])

    state = client.get(f"{PREFIX}/jobs/{job['id']}", headers=headers).json["data"]
    assert (state["status"], state["filled"], state["moved"], state["unmatched"], state["source_unverified"]) == ("success", 1, count, 1, 2)
    assert fill.student_id == expected.id
    assert (match.student_id, match.image_id, match.status, match.is_manual, match.confirmed_by) == (
        expected.id, image.id, MatchStatusEnum.confirmed, True, admin.id,
    )
    assert ConsumptionRecord.query.filter_by(student_id=expected.id, student_no="原始账号").count() == count
    assert all(row.student_id == other.id for row in untouched)
    task = db.session.get(TaskLog, job["id"])
    assert task.meta["operator_id"] == admin.id
    assert len(task.meta["approved_conflicts"]) == count


def test_batch_retry_resumes_refresh_after_committed_relink(setup_relink):
    client, headers, _, _, expected, other = setup_relink
    record = add_record("conflict", student_id=other.id)
    report = Report(report_type=ReportTypeEnum.personal_weekly, target_id=str(expected.id), period_start=DAY, period_end=DAY)
    db.session.add(report)
    db.session.commit()
    with patch.object(recompute_relinked_consumption, "delay", side_effect=RuntimeError("broker offline")):
        job = client.post(f"{PREFIX}/batch", headers=headers, json=SCOPE).json["data"]
    assert job["phase"] == "relink" and job["status"] == "failed"
    assert record.student_id == other.id
    retry_url = f"{PREFIX}/jobs/{job['id']}/retry"
    with patch.object(recompute_relinked_consumption, "delay"):
        assert client.post(retry_url, headers=headers).status_code == 200
    with patch("app.tasks.reports._prepare_personal_report", side_effect=RuntimeError("report failed")):
        recompute_relinked_consumption.run(job["id"])
    state = client.get(f"{PREFIX}/jobs/{job['id']}", headers=headers).json["data"]
    assert record.student_id == expected.id
    assert state["phase"] == "refresh" and state["status"] == "failed" and state["moved"] == 1
    with patch.object(recompute_relinked_consumption, "delay"):
        assert client.post(retry_url, headers=headers).status_code == 200
    with patch("app.services.consumption_student_relink.write_batch_relink") as write:
        recompute_relinked_consumption.run(job["id"])
        write.assert_not_called()
    assert db.session.get(TaskLog, job["id"]).status == "success"


def test_preview_uses_verified_enrollment_number_and_only_fills_missing_by_default(setup_relink):
    client, headers, _, _, expected, other = setup_relink
    fill = add_record("fill", student_no="00987", transaction_time=datetime(2026, 9, 2, 0, tzinfo=SHANGHAI))
    conflict = add_record("conflict", student_id=other.id, student_no=None, source_payload={"ACCNUM": ACCOUNT})
    unchanged = add_record("unchanged", student_id=expected.id)
    missing_raw = add_record("missing-data", source_payload={"CardCode": ACCOUNT})
    ambiguous_raw = add_record("ambiguous-data", source_payload={"AccNum": ACCOUNT, "accnum": "9876"})
    unmatched = add_record("unmatched", source_payload={"AccNum": "444", "CardCode": ACCOUNT})
    excluded = [
        add_record("upload", source_system=None),
        add_record("previous-day", transaction_time=datetime(2026, 9, 1, 23, 59, 59, tzinfo=SHANGHAI)),
        add_record("next-day", transaction_time=datetime(2026, 9, 3, 0, tzinfo=SHANGHAI)),
    ]
    db.session.commit()

    result = preview(client, headers)
    assert result["summary"] == {"total": 6, "fill": 1, "conflict": 1, "unchanged": 1, "unmatched": 1, "source_unverified": 2}
    assert result["fill"][0]["target_student"]["id"] == expected.id
    assert result["conflict"][0]["previous_students"] == [{"id": other.id, "name": other.name, "student_no": other.student_no}]
    scoped = preview(client, headers, {**SCOPE, "enrollment_student_no": ACCOUNT})
    assert scoped["summary"] == {"total": 3, "fill": 1, "conflict": 1, "unchanged": 1, "unmatched": 0, "source_unverified": 0}
    assert fill.student_id is None and conflict.student_id == other.id
    assert TaskLog.query.count() == 0

    with patch.object(recompute_relinked_consumption, "delay") as dispatch:
        response = apply_preview(client, headers, scoped["preview_token"], enrollment_student_no=ACCOUNT)
        assert response.status_code == 200
        job = response.json["data"]
        dispatch.assert_called_once_with(job["id"])
    assert job["status"] == "pending" and job["filled"] == 1 and job["moved"] == 0
    assert fill.student_id == expected.id and fill.student_name == expected.name
    assert fill.student_no == "00987" and fill.source_payload["AccNum"].strip() == ACCOUNT
    assert unchanged.student_id == expected.id and conflict.student_id == other.id
    assert all(row.student_id is None for row in [missing_raw, ambiguous_raw, unmatched, *excluded])


def test_historical_float_account_matches_integer_text_without_losing_leading_zeros(setup_relink):
    client, headers, _, _, with_leading_zeros, _ = setup_relink
    numeric_account = "1234"
    student = Student(name="数字账号", student_no="20260802", enrollment_student_no=numeric_account)
    db.session.add(student)
    legacy = add_record("legacy-float", student_no="1234.0", source_payload={"AccNum": 1234.0})
    add_record("leading-zeros", source_payload={"AccNum": "001234"})
    add_record("fraction", source_payload={"AccNum": 1234.5})
    add_record("text-with-dot", source_payload={"AccNum": "1234.0"})
    add_record("ambiguous-precision", source_payload={"AccNum": float(2**53)})
    db.session.commit()

    full = preview(client, headers)
    assert full["summary"] == {"total": 5, "fill": 2, "conflict": 0, "unmatched": 2, "source_unverified": 1, "unchanged": 0}
    assert [(entry["account_number"], entry["target_student"]["id"]) for entry in full["fill"]] == [
        (numeric_account, student.id), (ACCOUNT, with_leading_zeros.id),
    ]
    scoped = preview(client, headers, {**SCOPE, "enrollment_student_no": numeric_account})
    assert scoped["summary"]["total"] == 1
    with patch.object(recompute_relinked_consumption, "delay"):
        assert apply_preview(client, headers, scoped["preview_token"], enrollment_student_no=numeric_account).status_code == 200
    assert legacy.student_id == student.id
    assert legacy.student_no == "1234.0"
    assert type(legacy.source_payload["AccNum"]) is float


def test_diagnostics_compare_vendor_fields_without_using_them_to_link(setup_relink):
    client, headers, _, _, expected, other = setup_relink
    account_no = "80000001"
    other.student_no = account_no
    first = add_record("first", source_payload={"AccNum": int(account_no), "AccountPerCode": ACCOUNT, "CardCode": "0009"})
    second = add_record("second", source_payload={"AccNum": account_no, "PerCode": ACCOUNT})
    third = add_record("third", source_payload={"AccNum": "80000002", "CardCode": expected.student_no})
    db.session.commit()

    result = preview(client, headers)
    assert result["summary"]["unmatched"] == 3
    assert result["fill"] == result["conflict"] == []
    diagnostics = result["unmatched_diagnostics"]
    assert diagnostics["roster_with_enrollment_number"] == 1
    assert diagnostics["coverage"] == [
        {"field": "AccNum", "populated": 3, "enrollment_matches": 0, "current_matches": 2},
        {"field": "AccountPerCode", "populated": 2, "enrollment_matches": 2, "current_matches": 0},
        {"field": "CardCode", "populated": 2, "enrollment_matches": 0, "current_matches": 1},
    ]
    assert diagnostics["samples"] == [
        {"transaction_id": "first", "AccNum": account_no, "AccountPerCode": ACCOUNT, "CardCode": "0009"},
        {"transaction_id": "third", "AccNum": "80000002", "AccountPerCode": None, "CardCode": expected.student_no},
    ]
    assert apply_preview(client, headers, result["preview_token"]).status_code == 400
    assert first.student_id is None and second.student_id is None and third.student_id is None
    assert TaskLog.query.count() == 0


def test_rejects_stale_preview_atomically_and_requires_explicit_conflict_ids(setup_relink):
    client, headers, _, _, expected, other = setup_relink
    fill = add_record("fill")
    conflict = add_record("conflict", student_id=other.id)
    db.session.commit()
    result = preview(client, headers)
    invalid = apply_preview(client, headers, result["preview_token"], conflict_ids=[fill.id])
    assert invalid.status_code == 400
    expected.enrollment_student_no = "9999"
    db.session.commit()
    stale = apply_preview(client, headers, result["preview_token"], conflict_ids=[conflict.id])
    assert stale.status_code == 409
    assert fill.student_id is None and conflict.student_id == other.id
    assert TaskLog.query.count() == 0


def test_conflict_preserves_photo_and_refreshes_affected_logs_and_reports(setup_relink):
    client, headers, admin, _, expected, other = setup_relink
    conflict = add_record("conflict", student_id=other.id, student_name=other.name, student_no="旧现学号")
    fill = add_record("ignored-fill")
    db.session.refresh(conflict)
    original_payload = conflict.source_payload.copy()
    timestamp = conflict.transaction_time
    image = CapturedImage(capture_date=DAY, channel_id="A", captured_at=timestamp, image_path="/images/fixture.jpg")
    db.session.add(image)
    db.session.flush()
    match = MatchResult(
        consumption_record_id=conflict.id, image_id=image.id, student_id=other.id, match_date=DAY,
        status=MatchStatusEnum.confirmed, is_manual=True, confirmed_by=admin.id, confirmed_at=timestamp,
        time_diff_seconds=0.25, price_diff=0.5,
    )
    initial_log = NutritionLog(student_id=other.id, log_date=DAY, meal_count=1)
    untouched = Report(report_type=ReportTypeEnum.class_weekly, target_id=str(other.id), period_start=DAY, period_end=DAY, content={"old": True})
    reports = [Report(
        report_type=kind, target_id=str(student.id), period_start=DAY, period_end=day_end,
        content={"old": True}, created_at=timestamp, pushed_at=timestamp, push_status="sent", push_retry_count=2,
    ) for student in (other, expected) for kind, day_end in (
        (ReportTypeEnum.personal_weekly, date(2026, 9, 6)), (ReportTypeEnum.personal_monthly, date(2026, 9, 30)),
    )]
    db.session.add_all([match, initial_log, untouched, *reports])
    db.session.commit()
    result = preview(client, headers)
    with patch.object(recompute_relinked_consumption, "delay"):
        response = apply_preview(client, headers, result["preview_token"], link_missing=False, conflict_ids=[conflict.id])
    assert response.status_code == 200
    job = response.json["data"]
    assert job["filled"] == 0 and job["moved"] == 1
    assert fill.student_id is None
    assert conflict.student_id == match.student_id == expected.id
    assert conflict.student_name == expected.name and conflict.source_payload == original_payload
    assert conflict.student_no == "旧现学号"
    assert conflict.amount == 10 and conflict.transaction_time == timestamp
    assert (match.image_id, match.status, match.is_manual, match.confirmed_by, match.confirmed_at) == (
        image.id, MatchStatusEnum.confirmed, True, admin.id, timestamp,
    )
    assert (match.time_diff_seconds, match.price_diff) == (0.25, 0.5)
    task = db.session.get(TaskLog, job["id"])
    assert task.meta["operator_id"] == admin.id
    assert task.meta["approved_conflicts"][0]["previous_student_id"] == other.id

    with patch("app.tasks.reports.push_report_task.delay") as push:
        recompute_relinked_consumption.run(job["id"])
        recompute_relinked_consumption.run(job["id"])
        push.assert_not_called()
    state = client.get(f"{PREFIX}/jobs/{job['id']}", headers=headers).json["data"]
    assert state["status"] == "success" and state["logs_recomputed"] == 2 and state["reports_refreshed"] == 4
    assert initial_log.meal_count == 0
    assert NutritionLog.query.filter_by(student_id=expected.id, log_date=DAY).one()
    assert untouched.content == {"old": True}
    for report in reports:
        assert report.content["student_id"] == int(report.target_id)
        assert (report.push_status, report.pushed_at, report.push_retry_count, report.created_at) == ("sent", timestamp, 2, timestamp)


def test_enqueue_or_refresh_failure_can_retry_without_rewriting_ownership(setup_relink):
    client, headers, _, _, expected, _ = setup_relink
    record = add_record("fill")
    report = Report(report_type=ReportTypeEnum.personal_weekly, target_id=str(expected.id), period_start=DAY, period_end=DAY)
    match = MatchResult(consumption_record_id=record.id, match_date=DAY, status=MatchStatusEnum.matched)
    db.session.add_all([report, match])
    db.session.commit()
    result = preview(client, headers)
    with patch.object(recompute_relinked_consumption, "delay", side_effect=RuntimeError("broker offline")):
        response = apply_preview(client, headers, result["preview_token"])
    assert response.status_code == 200
    job = response.json["data"]
    assert job["status"] == "failed" and record.student_id == expected.id
    retry_url = f"{PREFIX}/jobs/{job['id']}/retry"
    with patch.object(recompute_relinked_consumption, "delay") as dispatch:
        assert client.post(retry_url, headers=headers).json["data"]["status"] == "pending"
        dispatch.assert_called_once_with(job["id"])
    with patch("app.tasks.reports._prepare_personal_report", side_effect=RuntimeError("report failed")):
        recompute_relinked_consumption.run(job["id"])
    assert db.session.get(TaskLog, job["id"]).status == "failed"
    assert NutritionLog.query.count() == 0
    assert record.student_id == match.student_id == expected.id
    with patch.object(recompute_relinked_consumption, "delay"):
        assert client.post(retry_url, headers=headers).status_code == 200
    recompute_relinked_consumption.run(job["id"])
    assert db.session.get(TaskLog, job["id"]).status == "success"
    assert client.post(retry_url, headers=headers).status_code == 409
    assert client.get(f"{PREFIX}/jobs", headers=headers).json["data"][0]["id"] == job["id"]

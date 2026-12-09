"""Sports settings must affect callbacks and browsing must stay admin-only."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

import pytest

from test_external_sports import app, headers, payload, PREFIX, START_TIME
from app import db
from app.api.sports import bp
from app.models import RoleEnum, SportRecord, Student, User
from app.services.report_health import period_health_context
from app.services.runtime_config import get_effective_config, persist_runtime_overrides
from app.utils.jwt_utils import generate_token


@pytest.fixture
def managed(app, tmp_path):
    app.config.update(SECRET_KEY="test-key-for-sports-management-32", JWT_ALGORITHM="HS256",
                      JWT_ACCESS_TOKEN_EXPIRES=timedelta(hours=1),
                      LOCAL_RUNTIME_CONFIG_PATH=str(tmp_path / "runtime.json"))
    app.register_blueprint(bp, url_prefix="/api/v1/sports")
    admin = User(name="管理员", role=RoleEnum.admin)
    teacher = User(name="教师", role=RoleEnum.teacher)
    db.session.add_all([admin, teacher])
    db.session.commit()
    return app.test_client(), {"Authorization": "Bearer " + generate_token(admin.id, "admin")}, {
        "Authorization": "Bearer " + generate_token(teacher.id, "teacher")}


def test_config_persists_and_changes_signature_and_school(managed, app):
    client, auth, _ = managed
    # Secrets are stored trimmed so a pasted trailing space cannot break signing.
    response = client.put("/api/v1/sports/config", headers=auth,
                          json={"school_ids": [" new-school "], "check_string": "  new-secret  "})
    assert response.status_code == 200
    config = client.get("/api/v1/sports/config", headers=auth).json["data"]
    assert config == {"school_ids": ["new-school"], "check_string_configured": True, "student_number_type": "student_no"}
    # Base app config remains unchanged, as it would be in another worker.
    assert app.config["SPORTS_PUSH_CHECK_STRING"] != "new-secret"
    assert client.post(PREFIX + "/results", headers=headers(), json=payload()).status_code == 401
    assert client.post(PREFIX + "/results", headers=headers(secret="new-secret"), json=payload()).status_code == 403
    body = payload()
    body["school_id"] = "new-school"
    assert client.post(PREFIX + "/results", headers=headers(secret="new-secret"), json=body).status_code == 200
    # An empty list restores unrestricted schools.
    assert client.put("/api/v1/sports/config", headers=auth, json={"school_ids": []}).status_code == 200
    assert client.post(PREFIX + "/results", headers=headers(secret="new-secret"), json=payload()).status_code == 200


def test_clearing_secret_restores_env_configuration(managed, app):
    client, auth, _ = managed
    app.config["SPORTS_PUSH_CHECK_STRING"] = ""
    assert client.put("/api/v1/sports/config", headers=auth, json={"check_string": "temp-secret"}).status_code == 200
    assert client.post(PREFIX + "/results", headers=headers(secret="temp-secret"), json=payload()).status_code == 200
    # Empty clears the override: intake falls back to the env value (unset → 503).
    assert client.put("/api/v1/sports/config", headers=auth, json={"check_string": ""}).status_code == 200
    assert client.get("/api/v1/sports/config", headers=auth).json["data"]["check_string_configured"] is False
    assert client.post(PREFIX + "/results", headers=headers(secret="temp-secret"), json=payload()).status_code == 503


def test_string_allowlist_entries_are_normalized(managed, app):
    client, auth, _ = managed
    # A hand-edited comma string must behave like the list form, never as a
    # substring match.
    persist_runtime_overrides(app.config, {"SPORTS_PUSH_ALLOWED_SCHOOL_IDS": " school-1 , school-2 "})
    assert client.get("/api/v1/sports/config", headers=auth).json["data"]["school_ids"] == ["school-1", "school-2"]
    body = payload()
    body["school_id"] = "school-1"
    assert client.post(PREFIX + "/results", headers=headers(), json=body).status_code == 200
    unlisted = payload()
    unlisted["school_id"] = "another-school"
    assert client.post(PREFIX + "/results", headers=headers(), json=unlisted).status_code == 403
    substring = payload()
    substring["school_id"] = "hool"
    assert client.post(PREFIX + "/results", headers=headers(), json=substring).status_code == 403


def test_concurrent_persists_do_not_lose_keys(managed, app):
    _, auth, _ = managed
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda index: persist_runtime_overrides(app.config, {f"KEY_{index}": index}), range(64)))
    effective = get_effective_config(app.config)
    assert all(effective.get(f"KEY_{index}") == index for index in range(64))


@pytest.mark.parametrize("body", [
    {"school_ids": "school-1"}, {"school_ids": [12]}, {"school_ids": ["x" * 129]},
    {"check_string": None}, {"check_string": 12}, {"check_string": "x" * 1025},
    {"student_number_type": None}, {"student_number_type": "card_no"}, {"student_number_type": []}, [], {},
])
def test_invalid_config(managed, body):
    client, auth, _ = managed
    assert client.put("/api/v1/sports/config", headers=auth, json=body).status_code == 400


def test_new_pushes_follow_setting_without_reinterpreting_old_events(managed):
    client, auth, _ = managed
    enrollment_owner = Student(student_no="020815", enrollment_student_no="000123", name="入学号归属")
    current_owner = Student(student_no="000123", name="现学号归属")
    no_enrollment = Student(student_no="000999", name="未登记入学号")
    db.session.add_all([enrollment_owner, current_owner, no_enrollment])
    db.session.commit()

    def bmi(**values):
        body = payload(**values)
        body["sport_type"] = 10
        assert client.post(PREFIX + "/results", headers=headers(), json=body).status_code == 200

    bmi(height=155, weight=50)
    bmi(person_id="020815", weight=56)
    config_url = "/api/v1/sports/config"
    assert client.put(config_url, headers=auth, json={"student_number_type": "enrollment_student_no"}).status_code == 200
    assert client.get(config_url, headers=auth).json["data"]["student_number_type"] == "enrollment_student_no"
    bmi(start_time=START_TIME + 2000, height=171)
    assert (enrollment_owner.height, enrollment_owner.weight) == (171, 56)  # The weight is from a current-number event.
    bmi(start_time=START_TIME + 1000, height=170, weight=55)
    bmi(person_id="000999", height=181)
    bmi(height=156, weight=50)  # Retry still updates the original event with its original number type.

    assert SportRecord.query.count() == 5
    assert (enrollment_owner.height, enrollment_owner.weight) == (171, 55)
    assert current_owner.height == 156
    assert no_enrollment.height is None
    result = client.get("/api/v1/sports/records?student=入学号归属", headers=auth).json["data"]
    assert result["total"] == 3
    new = result["items"][0]
    assert (new["person_id"], new["person_id_type"], new["student_name"]) == ("000123", "enrollment_student_no", "入学号归属")
    detail = client.get(f"/api/v1/sports/records/{new['id']}", headers=auth).json["data"]
    assert detail["student_name"] == "入学号归属"
    assert SportRecord.query.filter_by(person_id="000999").one().student is None

    day = date(2026, 9, 15)
    reports = period_health_context([(student.id, student.id, day, day) for student in (enrollment_owner, current_owner)])
    assert reports[enrollment_owner.id]["sports"]["measurements"]["height"]["value"] == 170  # Reports require a complete measurement.
    assert reports[current_owner.id]["sports"]["measurements"]["height"]["value"] == 156


def test_invalid_deployment_number_type_never_falls_back(managed, app):
    client, auth, _ = managed
    app.config["SPORTS_PUSH_STUDENT_NUMBER_TYPE"] = "invalid"
    assert client.get("/api/v1/sports/config", headers=auth).json["data"]["student_number_type"] is None
    assert client.post(PREFIX + "/results", headers=headers(), json=payload()).status_code == 503
    assert SportRecord.query.count() == 0
    assert client.put("/api/v1/sports/config", headers=auth, json={"student_number_type": "student_no"}).status_code == 200
    assert client.post(PREFIX + "/results", headers=headers(), json=payload()).status_code == 200


def test_browsing_filters_and_metrics(managed):
    client, auth, _ = managed
    db.session.add(Student(student_no="000123", name="测试学生"))
    db.session.commit()
    assert client.post(PREFIX + "/results", headers=headers(), json=payload(interrupt_count=2)).status_code == 200
    body = payload(person_id="", score=0)
    body["sport_type"] = 99
    assert client.post(PREFIX + "/results", headers=headers(), json=body).status_code == 200
    meta = client.get("/api/v1/sports/meta", headers=auth).json["data"]
    assert {"id": 1, "name": "跳绳"} in meta["sports"]
    assert {"id": 3, "name": "AI操场吧"} in meta["products"]
    data = client.get("/api/v1/sports/records?page_size=1", headers=auth).json["data"]
    assert data["total"] == 2 and data["total_pages"] == 2
    item = data["items"][0]
    assert item["person_id"] == ""
    assert item["score"] == 0 and item["score_unit"] is None
    assert item["sport_name"] is None  # Unknown sport types stay nameless.
    assert "raw_result" not in item  # The list stays light; the detail serves the vendor payload.
    detail = client.get(f"/api/v1/sports/records/{item['id']}", headers=auth).json["data"]
    assert detail["raw_result"]["score"] == 0
    assert detail["received_at"].endswith("+00:00")
    assert client.get("/api/v1/sports/records/999999", headers=auth).status_code == 404
    data = client.get("/api/v1/sports/records?student=测试&sport_type=1&mode=1&school_id=school-1&date_from=2026-09-15&date_to=2026-09-15", headers=auth).json["data"]
    assert data["total"] == 1
    item = data["items"][0]
    assert item["student_name"] == "测试学生"
    assert item["sport_name"] == "跳绳"
    detail = client.get(f"/api/v1/sports/records/{item['id']}", headers=auth).json["data"]
    assert detail["raw_result"]["interrupt_count"] == 2
    for query in ("student=missing", "school_id=missing", "mode=2", "date_to=2026-09-14", "date_from=2026-09-16"):
        assert client.get("/api/v1/sports/records?" + query, headers=auth).json["data"]["total"] == 0
    for query in ("sport_type=abc", "mode=3", "date_from=bad", "date_from=2026-09-16&date_to=2026-09-15"):
        assert client.get("/api/v1/sports/records?" + query, headers=auth).status_code == 400


def test_admin_only(managed):
    client, _, teacher = managed
    for path in ("config", "records", "meta"):
        assert client.get("/api/v1/sports/" + path).status_code == 401
        assert client.get("/api/v1/sports/" + path, headers=teacher).status_code == 403
    assert client.put("/api/v1/sports/config", headers=teacher, json={"school_ids": ["other"]}).status_code == 403

from datetime import timedelta
from io import BytesIO
from math import nextafter

import pytest
from PIL import Image

from app import db
from app.api.reports import bp as reports_bp
from app.models import Class, Grade, NutritionLog, Report, ReportTypeEnum, Stage, Student
from app.modules.students.models.organization import StageTypeEnum
from app.services.nutrition_service import NutritionService
from app.services.report_advice import build_advice_snapshot
from app.services.report_assessment import assess_personal_report, reference_profile, student_reference_profile
from app.services.report_assessment_ranges import DEFAULT_ASSESSMENT_RANGES
from app.services.report_assessment_scoring import DEFAULT_ASSESSMENT_SCORING
from app.services.report_exports import render_group_png, render_personal_png
from app.services.report_presentation import serialize_personal_reports
from app.services.report_senior_nutrition import (
    DEFAULT_SENIOR_WEIGHTS, SENIOR_REFERENCE_KEY, SENIOR_WEIGHTS_CONFIG_KEY, is_senior_profile, senior_reference,
)
from app.services.runtime_config import persist_runtime_overrides
from tests.test_report_health import sport
from tests.test_report_nutrient_gains import DAY, report_db  # noqa: F401


def reference(sex="男", height=155, weight=60):
    profile = reference_profile(as_of=DAY, age=18, gender=sex, grade_name="高三")
    measurements = {key: {"value": value, "date": DAY.isoformat()} for key, value in (("height", height), ("weight", weight))}
    return profile, senior_reference(
        profile, measurements, weights=DEFAULT_SENIOR_WEIGHTS, grade_min_scores=DEFAULT_ASSESSMENT_SCORING["grade_min_scores"],
    )


def by_key(result):
    return {field["key"]: field for field in result["fields"]}


def test_document_example_uses_unrounded_target_weight():
    _, result = reference()
    measurement = result["measurement"]
    nutrients = result["nutrients"]
    assert result["age"] == 17
    assert measurement["category"] == "overweight"
    assert measurement["calculation_weight_kg"] == pytest.approx(56.93925)
    assert nutrients["calories"]["lower"] == pytest.approx(2509.4923512)
    assert nutrients["calories"]["upper"] == pytest.approx(3067.1573181)
    assert nutrients["protein"]["low_boundary"] == pytest.approx(56.93925)
    assert nutrients["protein"]["lower"] == pytest.approx(71.1740625)
    assert reference(height=185, weight=80)[1]["measurement"]["calculation_weight_kg"] == 80
    assert reference(height=175, weight=80)[1]["measurement"]["calculation_weight_kg"] == pytest.approx(72.58125)


@pytest.mark.parametrize(("sex", "bmi", "category"), [
    ("男", 17.7, "thinness"), ("男", 17.701, "reference"), ("男", 23.699, "reference"), ("男", 23.7, "overweight"),
    ("女", 17.2, "thinness"), ("女", 17.201, "reference"), ("女", 23.799, "reference"), ("女", 23.8, "overweight"),
    ("男", 27.6, "obesity"), ("女", 27.6, "obesity"),
])
def test_bmi_boundaries_without_rounding(sex, bmi, category):
    _, result = reference(sex, height=150, weight=round(bmi * 9 / 4, 6))
    assert result["measurement"]["category"] == category


def test_tier_edges_default_scores_and_calcium_ul():
    profile, snapshot = reference(sex="女")
    bounds = snapshot["nutrients"]
    assert bounds["protein"]["low_boundary"] / bounds["protein"]["lower"] == pytest.approx(50 / 60)
    assert bounds["carbohydrate"]["low_boundary"] == 150

    def assess(values):
        return assess_personal_report({"student_profile": profile, SENIOR_REFERENCE_KEY: snapshot,
                                       "meal_projection": {"avg_nutrients": values}})

    lows = {"calories": 5, "protein": 5, "carbohydrate": 5, "fat": 3, "calcium": 3, "fiber": 2}
    for key, band in bounds.items():
        low, lower, upper, high = (band[name] for name in ("low_boundary", "lower", "upper", "high_boundary"))
        weight, low_points = DEFAULT_SENIOR_WEIGHTS[key], lows[key]
        cases = [(0, "low", 0), (nextafter(low, 0), "low", low_points), (low, "slightly_low", weight - low_points),
                 (nextafter(lower, 0), "slightly_low", weight - low_points), (lower, "met", weight)]
        if upper is not None:
            penalized = key in ("calories", "carbohydrate", "fat")
            slight_points, high_points = (weight - low_points, low_points) if penalized else (weight, weight)
            cases += [(upper, "met", weight), (nextafter(upper, float("inf")), "slightly_high", slight_points),
                      (high, "slightly_high", slight_points), (nextafter(high, float("inf")), "high", high_points)]
        for value, status, score in cases:
            field = by_key(assess({key: value}))[key]
            assert (field["status_key"], field["score"]) == (status, score), (key, value)
        assert by_key(assess({}))[key]["status"] == "暂无数据"
    assert by_key(assess({"calcium": 2000}))["calcium"]["above_ul"] is False
    assert by_key(assess({"calcium": 2001}))["calcium"]["above_ul"] is True
    assert by_key(assess({"calcium": 2001}))["calcium"]["score"] == 14
    result = assess(dict.fromkeys(bounds, 1))
    assert (result["score"], result["level"]) == (23, "D")
    assert assess({key: band["lower"] for key, band in bounds.items()})["score"] == 100


def test_senior_reports_keep_their_snapshot_and_render_in_both_formats(report_db):
    report_db.app.register_blueprint(reports_bp, url_prefix="/api/v1/reports")
    student, log = report_db.student, report_db.log
    report_db.grade.name = "高二"
    student.age = 18
    service = NutritionService()
    sport(student, "2026-10-01T08:00:00", kind=10, height=155, weight=60)
    sport(student, "2026-10-19T08:00:00", kind=10, height=178)
    sport(student, "2026-10-19T09:00:00", kind=10, weight=90)
    sport(student, "2026-10-20T08:00:00", kind=10, height=190, weight=80)
    daily = {"calories": 2788, "protein": 80, "carbohydrate": 400, "fat": 80, "fiber": 27, "calcium": 2100}
    nutrients = {key: value * .4 for key, value in daily.items()}
    log.nutrient_totals = {**nutrients, "_quality_version": 3, "_meal_slots": ["lunch"], "_meals": [{"slot": "lunch", "nutrients": nutrients}]}
    persist_runtime_overrides(report_db.app.config, {"REPORT_ASSESSMENT_RANGES": {**DEFAULT_ASSESSMENT_RANGES, "enabled": True}})
    content = service.generate_personal_report(student.id, DAY, DAY)
    assert content[SENIOR_REFERENCE_KEY]["measurement"]["date"] == "2026-10-01"
    assert content["nutrition_assessment"]["score"] == content["overall_score"] == 100
    assert content["nutrition_assessment"]["reference_source"] == "senior_nutrition"
    assert content["nutrition_assessment"]["reference_count"] == 6

    saved = Report(report_type=ReportTypeEnum.personal_weekly, target_id=str(student.id), period_start=DAY, period_end=DAY, content=content)
    db.session.add(saved)
    db.session.commit()
    weights = {**DEFAULT_SENIOR_WEIGHTS, "calcium": 15, "calories": 20}
    persist_runtime_overrides(report_db.app.config, {SENIOR_WEIGHTS_CONFIG_KEY: weights})
    student.gender = None
    with report_db.app.test_request_context():
        view = serialize_personal_reports([saved], include_html=True)[0]["content"]
    assert view[SENIOR_REFERENCE_KEY]["weights"] == DEFAULT_SENIOR_WEIGHTS
    assert view["nutrition_assessment"]["score"] == 100
    for key in ("presentation_html", "brief_presentation_html"):
        assert "按目标体重 56.9 kg 计算（实测 60.0 kg）" in view[key]
        assert "超过钙参考上限" in view[key]
        assert 'data-nutrient="cholesterol"' not in view[key]
    for report_format in ("brief", "detailed"):
        with Image.open(BytesIO(render_personal_png(view, report_format=report_format))) as report_image:
            assert report_image.height > report_image.width

    generated = service.generate_personal_report(student.id, DAY, DAY)
    assert generated[SENIOR_REFERENCE_KEY]["weights"] == weights
    incomplete = generated["nutrition_assessment"]
    assert incomplete["score"] is None and incomplete["assessed_count"] == 2
    assert "性别" in incomplete["reason"]


def test_group_senior_uses_individual_eligibility_with_mixed_stages(report_db):
    student, log = report_db.student, report_db.log
    report_db.grade.stage.stage_type = StageTypeEnum.senior
    missing = Student(student_no="missing-bmi", name="无体测学生", gender="女", class_=report_db.class_)
    junior_stage = Stage(name="初中", campus=report_db.campus, stage_type=StageTypeEnum.junior)
    junior_class = Class(name="初三一班", grade=Grade(name="初三", stage=junior_stage))
    junior = Student(student_no="junior", name="初中学生", age=14, gender="男", class_=junior_class)
    db.session.add_all([missing, junior])
    db.session.flush()
    sport(student, "2026-10-19T08:00:00", kind=10, height=175, weight=60)
    sport(missing, "2026-10-20T08:00:00", kind=10, height=165, weight=55)
    daily = {"calories": 2900, "protein": 80, "carbohydrate": 412.5, "fat": 80, "fiber": 27, "calcium": 1100}
    nutrients = {key: value * .4 for key, value in daily.items()}
    totals = {**nutrients, "_quality_version": 3, "_meal_slots": ["lunch"], "_meals": [{"slot": "lunch", "nutrients": nutrients}]}
    log.nutrient_totals = totals
    db.session.add(NutritionLog(student_id=missing.id, log_date=DAY, nutrient_totals=totals, meal_count=1))
    junior_daily = {"calories": 2450, "protein": 65, "fat": 65, "carbohydrate": 350, "fiber": 25, "calcium": 900}
    junior_nutrients = {key: value * .4 for key, value in junior_daily.items()}
    db.session.add(NutritionLog(student_id=junior.id, log_date=DAY, meal_count=1, nutrient_totals={
        **junior_nutrients, "_quality_version": 3, "_meal_slots": ["lunch"], "_meals": [{"slot": "lunch", "nutrients": junior_nutrients}],
    }))
    db.session.flush()

    for scope, obj in (("class", report_db.class_), ("grade", report_db.grade), ("campus", report_db.campus)):
        content = NutritionService().generate_group_report(scope, obj.id, DAY, DAY)
        health, meals = content["health_summary"], content["group_analysis"]
        assessed = 2 if scope == "campus" else 1
        assert health["assessed_students"] == assessed
        assert health["distribution"][0]["count"] == assessed
        assert (meals["assessed_students"], meals["passed_students"]) == (assessed, assessed)
        fields = {field["key"]: field for field in health["core"]}
        assert fields["calories"]["count"] == assessed + 1 and fields["calories"]["assessed_count"] == assessed
        assert fields["calcium"]["status_counts"]["met"] == 2
        assert fields["calcium"]["pass_rate"] == 100
        assert all(person.student_no not in str(content) for person in (student, missing, junior))
    with Image.open(BytesIO(render_group_png({**content, "report_type": "campus_weekly"}))) as report_image:
        assert report_image.height > report_image.width
    assert NutritionService().generate_group_report("class", junior_class.id, DAY, DAY).get("senior_nutrition_model") is None


def test_senior_projection_compares_before_display_rounding(report_db):
    report_db.grade.name = "高二"
    report_db.log.nutrient_totals = {"_quality_version": 3, "_meal_slots": ["lunch"],
                                     "_meals": [{"slot": "lunch", "nutrients": {"fiber": 24.99 * .4}}]}
    report = NutritionService().generate_personal_report(report_db.student.id, DAY, DAY)
    assert report["meal_projection"]["avg_nutrients"]["fiber"] == 25
    assert by_key(report["nutrition_assessment"])["fiber"]["status"] == "轻微偏低"
    assert report["nutrition_assessment"]["score"] is None


@pytest.mark.parametrize(("stage_type", "senior"), [(None, True), (StageTypeEnum.other, True), (StageTypeEnum.junior, False)])
def test_stage_name_fallback_honors_explicit_type(report_db, stage_type, senior):
    report_db.grade.stage.name = "高中部"
    report_db.grade.stage.stage_type = stage_type
    report_db.grade.name = "一年级"
    report_db.class_.name = "1班"
    profile = student_reference_profile(report_db.student, DAY)
    assert is_senior_profile(profile) is senior
    assert profile["senior_grade"] == ("senior_1" if senior else None)


def test_three_lunches_meet_exact_cutoffs_in_personal_and_group_reports(report_db):
    report_db.grade.stage.name = "高中部"
    report_db.grade.stage.stage_type = StageTypeEnum.other
    report_db.grade.name = "一年级"
    report_db.class_.name = "1班"
    student = report_db.student
    sport(student, kind=10, height=175, weight=60)
    nutrients = {"calories": 1160, "protein": 32, "fat": 32, "carbohydrate": 165, "fiber": 10, "calcium": 400}
    totals = {**nutrients, "_quality_version": 3, "_meal_slots": ["lunch"], "_meals": [{"slot": "lunch", "nutrients": nutrients}]}
    report_db.log.nutrient_totals = totals
    for offset in (1, 2):
        db.session.add(NutritionLog(student_id=student.id, log_date=DAY + timedelta(days=offset), nutrient_totals=totals, meal_count=1))
    db.session.flush()

    service = NutritionService()
    end = DAY + timedelta(days=2)
    personal = service.generate_personal_report(student.id, DAY, end)
    assert personal["meal_projection"]["unrounded_nutrients"]["fiber"] == 25
    assert personal["meal_projection"]["unrounded_nutrients"]["calcium"] == 1000
    assert personal["nutrition_assessment"]["passed_count"] == 6
    assert personal["overall_score"] == 100
    group = service.generate_group_report("grade", report_db.grade.id, DAY, end)
    assert group["advice_grade"] == "senior_1"
    assert group["group_analysis"]["passed_students"] == 1
    fields = {field["key"]: field for field in group["health_summary"]["core"]}
    assert fields["fiber"]["passed_count"] == fields["calcium"]["passed_count"] == 1


@pytest.mark.parametrize(("calcium", "normal"), [(700, False), (950, False), (1000, True), (2100, False)])
def test_calcium_controls_normal_diet_advice(report_db, calcium, normal):
    report_db.grade.name = "高二"
    student = report_db.student
    sport(student, kind=10, height=175, weight=60)
    nutrients = {"calories": 1160, "protein": 32, "fat": 32, "carbohydrate": 165, "fiber": 10, "calcium": calcium * .4}
    report_db.log.nutrient_totals = {
        **nutrients, "_quality_version": 3, "_meal_slots": ["lunch"], "_meals": [{"slot": "lunch", "nutrients": nutrients}],
    }
    service = NutritionService()
    personal = service.generate_personal_report(student.id, DAY, DAY)
    for scope, content in (("personal", personal),
                           ("class", service.generate_group_report("class", report_db.class_.id, DAY, DAY)),
                           ("grade", service.generate_group_report("grade", report_db.grade.id, DAY, DAY))):
        snapshot = build_advice_snapshot(content, f"{scope}_weekly", {}, chooser=lambda phrases: phrases[0])
        rule_ids = {item["rule_id"] for item in snapshot["items"]}
        assert (f"{scope}.diet.normal" in rule_ids) is normal
        if scope == "grade":
            assert ("grade.coordination.senior_2.normal" in rule_ids) is normal

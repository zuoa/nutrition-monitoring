"""Group health reports retain personal reference rules without identifying students."""

import io
from copy import deepcopy
from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import patch

from flask import Flask
from PIL import Image
import pytest

from app import db
from app.api.reports import bp as reports_bp
from app.models import Campus, Class, Dish, Grade, NutritionLog, Report, ReportTypeEnum, School, Stage, Student
from app.services.nutrition_service import NutritionService
from app.services.report_advice import build_advice_snapshot
from app.services.report_assessment_ranges import DEFAULT_ASSESSMENT_RANGES
from app.services.report_exports import render_group_png
from app.services.report_group_health import build_group_health, group_period_comparison, group_report_view
from app.services.report_presentation import render_group_html, serialize_group_report
from app.tasks.reports import _generate_group_report
from tests.test_report_dining_features import add_recognition
from tests.test_report_health import sport

START, END = date(2026, 10, 19), date(2026, 10, 23)


@pytest.fixture
def group_db(tmp_path):
    app = Flask(__name__)
    app.config.update(SQLALCHEMY_DATABASE_URI="sqlite:///:memory:", SQLALCHEMY_TRACK_MODIFICATIONS=False,
                      APP_TIMEZONE="Asia/Shanghai", LOCAL_RUNTIME_CONFIG_PATH=str(tmp_path / "runtime.json"))
    db.init_app(app)
    app.register_blueprint(reports_bp, url_prefix="/api/v1/reports")
    with app.app_context():
        db.create_all()
        school = School(name="测试学校")
        db.session.add(school)
        db.session.flush()
        campus = Campus(name="东校区", school_id=school.id)
        db.session.add(campus)
        db.session.flush()
        stage = Stage(name="高中", campus_id=campus.id)
        db.session.add(stage)
        db.session.flush()
        grade = Grade(name="高二", stage_id=stage.id)
        db.session.add(grade)
        db.session.flush()
        classes = [Class(name=f"{index}班", grade_id=grade.id) for index in (1, 2)]
        db.session.add_all(classes)
        db.session.flush()
        students = [Student(student_no=f"group-{index}", name=f"不应公开学生{index}", class_id=classes[index // 2].id,
                            age=16, gender="男" if index != 1 else "女") for index in range(3)]
        db.session.add_all(students)
        db.session.commit()
        yield SimpleNamespace(app=app, campus=campus, grade=grade, classes=classes, students=students)
        db.session.remove()
        db.drop_all()


def averages(**values):
    return {"projection": {"avg_nutrients": {"calories": 2900, "protein": 75, "fat": 80, "carbohydrate": 420,
                                             "fiber": 25, "calcium": 800, **values}}}


def report_content(summary=None, scope="class"):
    return {"scope_type": scope, "scope_id": 1, "scope_name": "高二（2）班" if scope == "class" else "高二年级",
            "period_start": START.isoformat(), "period_end": END.isoformat(), "report_type": f"{scope}_weekly",
            "student_count": 3, "organization_name": "测试学校", "health_summary": summary or {},
            "analysis_basis": "student_period_average"}


def test_equal_student_weights_missing_references_and_calcium_chart(group_db):
    students = group_db.students
    students[2].age = 18
    inputs = [averages(), averages(calories=2350, protein=60, fat=65, carbohydrate=340, calcium=0),
              averages(calories=2000, protein=None, fat=None, carbohydrate=None, fiber=None, calcium=None)]
    result = build_group_health(students, inputs, {}, START, END)
    assert sum(result["body_distribution"].values()) == len(students)
    fields = {field["key"]: field for field in result["core"]}
    assert result["assessed_students"] == 2 and result["unassessed_students"] == 1
    assert [row["count"] for row in result["distribution"]] == [2, 0, 0, 0]
    assert sum(row["percentage"] for row in result["distribution"]) == 100
    assert fields["calories"]["value"] == 2416.7
    assert fields["calories"]["tone"] == "unknown"  # No mismatched reference denominator.
    assert fields["protein"]["value"] == 67.5 and fields["protein"]["count"] == 2
    assert fields["calcium"]["value"] == 400 and fields["calcium"]["tone"] == "unknown"
    achievement = {row["key"]: row for row in result["class_achievement"]}
    assert achievement["calories"] == {"key": "calories", "label": "能量", "passed": 1, "assessed": 1, "total": 2, "rate": 100}
    assert achievement["calcium"]["assessed"] == 0 and achievement["calcium"]["rate"] is None
    view = group_report_view(report_content(result))
    calcium = next(point for point in view["chart"]["points"] if point["index"] == 5)
    assert calcium["ratio"] == 50
    assert not any(point["index"] == 0 for point in view["chart"]["points"])
    assert not any(student.name in str(result) or student.student_no in str(result) for student in students)


def test_sports_scope_modes_previous_projects_and_observed_participation(group_db):
    first, second, third = group_db.students
    for kind in (1, 1, 1, 2, 99):
        sport(first, kind=kind)
    sport(third, kind=6)
    sport(third, kind=6)
    sport(first, "2026-10-12T00:00:00", kind=7)
    for kind, mode in ((1, 2), (9, 1), (10, 1)):
        sport(second, kind=kind, mode=mode)
    outsider = Student(student_no="outside-group", name="其他范围学生")
    db.session.add(outsider)
    db.session.flush()
    sport(outsider)
    observed = {"date": START.isoformat(), "slot": "lunch", "source": "observed"}
    estimated = {"date": START.isoformat(), "slot": "breakfast", "source": "estimated"}
    attendance = {first.id: {"records": [observed, observed, estimated]}, second.id: {"records": [estimated]}}
    result = build_group_health(group_db.students, [averages(), averages(fat=400), averages()], attendance, START, END)
    assert result["participating_students"] == 1
    assert result["sports"] == {"practice_count": 7, "previous_practice_count": 1, "practice_delta": 6,
                                "previous_has_records": True, "participants": 2, "previous_participants": 1,
                                "new_participants": 1, "unrecorded_students": 1,
                                "run_distance_m": 0, "run_energy_kcal": 0, "run_count": 0, "run_energy_count": 0,
                                "top_projects": [{"name": "跳绳", "count": 3}, {"name": "仰卧起坐", "count": 2},
                                                 {"name": "跳远", "count": 1}], "other_count": 1}
    focus = {row["label"]: row["count"] for row in result["focus"]}
    assert focus["早餐记录不多于2次"] == 1
    assert focus["营养D级且未见练习记录"] == 1


def test_class_and_grade_sunshine_run_totals_and_observations(group_db):
    first, second, third = group_db.students
    sport(first, kind=10, height=170, weight=60)
    sport(first, kind=19, score=1000)
    sport(second, kind=19, score=500)
    sport(third, kind=10, height=160, weight=50)
    sport(third, kind=19, score=2000)
    attendance = {first.id: {"records": [{"date": START.isoformat(), "slot": "breakfast", "source": "observed"}]}}
    summary = build_group_health(group_db.students, [averages()] * 3, attendance, START, END)
    sports = summary["sports"]
    assert (sports["run_distance_m"], sports["run_energy_kcal"], sports["run_count"], sports["run_energy_count"]) == (3500, 160, 3, 2)
    for scope in ("class", "grade"):
        with group_db.app.test_request_context():
            html = render_group_html(report_content(summary, scope), embed_fonts=False)
        assert "本周阳光跑累计里程（千米）" in html and "3.5" in html and "160" in html
        assert "1 次缺少体重" in html
        if scope == "class":
            assert "食动配合" in html and "结合家庭及其他窗口用餐情况" in html
        else:
            assert "体育观察" in html and "膳食观察" in html
            assert "本周 3 人有体育记录，累计 3 次" in html
            assert "早餐 1 次" in html


def test_weekly_body_distribution_uses_bmi_snapshots_for_each_scope(group_db):
    first, second, third = group_db.students
    fourth, fifth = [Student(student_no=f"group-{index}", name=f"不应公开学生{index}", class_id=third.class_id,
                             age=16, gender="男") for index in (3, 4)]
    db.session.add_all([fourth, fifth])
    db.session.flush()
    sport(first, "2026-10-01T08:00:00", kind=10, height=170, weight=46)
    sport(second, kind=10, height=170, weight=58)
    sport(third, kind=10, height=170, weight=72)
    sport(fourth, kind=10, height=170, weight=85)
    sport(fifth, "2026-10-24T08:00:00", kind=10, height=170, weight=58)

    service = NutritionService()
    cases = [("class", first.class_id, {"thinness": 1, "reference": 1}, 0, "脂肪供给偏高"),
             ("grade", group_db.grade.id, {"thinness": 1, "reference": 1, "overweight": 1, "obesity": 1, "unknown": 1},
              2, "热门菜品前三")]
    for scope, scope_id, expected, heavier, next_heading in cases:
        generated = service.generate_group_report(scope, scope_id, START, END)
        assert generated["health_summary"]["body_distribution"] == expected
        with group_db.app.test_request_context():
            html = render_group_html({**generated, "report_type": f"{scope}_weekly"}, embed_fonts=False)
        heading = "班级体型分布" if scope == "class" else "年级体型分布"
        section = html.split('<div class="body-distribution">', 1)[1]
        assert section.index(heading) < section.index(next_heading)
        assert "仅展示汇总人数 · 不公开个人信息" in section
        assert "<dt>偏瘦</dt>" in section and "<dt>正常</dt>" in section
        assert f'<dt>偏胖</dt>\n      <dd><strong class="numeric">{heavier}</strong><small>人</small></dd>' in section
        assert ("待评价 1 人" in section.split('</dl>', 1)[1].split('</div>', 1)[0]) == (scope == "grade")
        assert all(student.name not in html and student.student_no not in html for student in (first, second, third, fourth, fifth))


def test_empty_group_and_missing_previous_sports_do_not_invent_changes(group_db):
    empty = build_group_health([], [], {}, START, END)
    assert empty["assessed_students"] == empty["unassessed_students"] == 0
    assert empty["sports"]["practice_delta"] is None
    assert all(field["value"] is None for field in empty["core"])
    sport(group_db.students[0])
    result = build_group_health(group_db.students, [averages()] * 3, {}, START, END)
    assert result["sports"]["practice_count"] == 1 and result["sports"]["practice_delta"] is None
    html = render_group_html(report_content(result))
    assert "暂无对比" in html and "体重超标" not in html
    assert "暂无可分类的 BMI 记录 · 待评价 3 人" in html
    cards = html.split('<dl class="body-distribution-cards">', 1)[1].split('</dl>', 1)[0]
    assert cards.count('<strong class="numeric">—</strong>') == 3


def test_class_guidance_uses_five_nutrients_and_participant_change(group_db):
    first, second, _ = group_db.students
    sport(first, "2026-10-12T08:00:00")
    sport(first)
    sport(second)
    ranges = deepcopy(DEFAULT_ASSESSMENT_RANGES)
    ranges["enabled"] = True
    normal = averages(calories=2000, protein=60, carbohydrate=300, fiber=25, fat=50, calcium=800)
    inputs = [normal, normal, normal]
    summary = build_group_health(group_db.students, inputs, {}, START, END, assessment_ranges=ranges, advice_scope="class")
    assert summary["sports"]["previous_participants"] == 1
    assert summary["sports"]["new_participants"] == 1
    content = report_content(summary)
    snapshot = build_advice_snapshot(content, "class_weekly", {}, chooser=lambda phrases: phrases[0])
    advice = {item["category"]: item["text"] for item in snapshot["items"]}
    assert "处于参考范围" in advice["diet"]
    assert "本周有体育记录2人，较上周增加1人" in advice["sports"]
    changed = build_group_health(group_db.students,
                                 [averages(calories=2000, protein=20, carbohydrate=300, fiber=25, fat=100, calcium=500)] * 3,
                                 {}, START, END, assessment_ranges=ranges)
    changed_advice = build_advice_snapshot(report_content(changed), "class_weekly", {}, chooser=lambda phrases: phrases[0])
    assert [item["rule_id"] for item in changed_advice["items"] if item["category"] == "diet"] == [
        "class.diet.protein.low", "class.diet.fat.high",
    ]


def test_class_monthly_generation_rebuilds_previous_metrics_without_report(group_db):
    group_db.app.config["REPORT_ASSESSMENT_RANGES"] = {"enabled": True}
    first, second, _ = group_db.students
    for month, nutrients in (
        (6, {"calories": 725, "protein": 20, "fat": 20, "carbohydrate": 105, "fiber": 7, "calcium": 275}),
        (7, {"calories": 200, "protein": 3, "fat": 30, "carbohydrate": 20, "fiber": 2, "calcium": 100}),
    ):
        for day in range(1, 10):
            db.session.add(NutritionLog(student_id=first.id, log_date=date(2026, month, day), meal_count=1, nutrient_totals={
                "_quality_version": 3, "_meal_slots": ["breakfast"], "_meals": [{"slot": "breakfast", "nutrients": nutrients}],
            }))
    sport(first, "2026-06-01T08:00:00", kind=10, height=175, weight=60)
    sport(first, "2026-06-10T08:00:00")
    sport(first, "2026-07-10T08:00:00")
    sport(second, "2026-07-10T08:00:00")
    db.session.commit()

    report_id = _generate_group_report.run("class", group_db.classes[0].id, "2026-07-01", "2026-07-31", "class_monthly")
    report = db.session.get(Report, report_id)
    metrics = report.content["health_summary"]["advice_metrics"]
    assert not report.content["period_comparison"]["has_report"]
    assert metrics["breakfast_threshold"] == 9
    assert metrics["previous"] == {"assessed_students": 1, "cd_count": 0, "breakfast": 0, "fat": 0, "d": 0,
                                   "participants": 1, "unrecorded": 1}
    assert metrics["current"] == {"assessed_students": 1, "cd_count": 1, "breakfast": 1, "fat": 1, "d": 1,
                                  "participants": 2, "unrecorded": 0}
    items = {item["rule_id"]: item["text"] for item in report.content["advice_snapshot"]["items"]}
    assert "本月有体育记录2人，较上月增加1人" in items["class.sports.participants.up"]
    assert "早餐记录不多于9次" in items["class.family.breakfast_up"]
    with group_db.app.test_request_context():
        preview = serialize_group_report(report, include_html=True)["content"]["presentation_html"]
    assert all(phrase in preview for phrase in items.values())
    with Image.open(io.BytesIO(render_group_png(report.content))) as image:
        assert image.width == 1600 and image.height > 1500


def test_grade_advice_uses_each_periods_weight_and_requires_complete_run_estimates(group_db):
    first, second, _ = group_db.students
    sport(first, "2026-10-10T08:00:00", kind=10, height=170, weight=60)
    sport(first, "2026-10-12T08:00:00", kind=19, score=1000)
    sport(first, kind=10, height=170, weight=72)
    sport(first, kind=19, score=1000)
    sport(second, kind=22).product_type = 3  # A separate feed for another sport does not change the running comparison.
    service = NutritionService()
    generated = service.generate_group_report("grade", group_db.grade.id, START, END)
    assert generated["health_summary"]["advice_metrics"]["run_energy"] == {"current": 72, "previous": 60}
    items = build_advice_snapshot(generated, "grade_weekly", {})["items"]
    assert any(item["rule_id"] == "grade.sports.senior_2.up" and "增加12.0千卡" in item["text"] for item in items)
    sport(second, kind=19, score=2000)  # Distance is valid, but there is no weight for this runner.
    generated = service.generate_group_report("grade", group_db.grade.id, START, END)
    assert generated["health_summary"]["advice_metrics"]["run_energy"] == {"previous": 60}
    assert all(item["category"] != "sports" for item in build_advice_snapshot(generated, "grade_weekly", {})["items"])


def test_missing_gender_uses_the_same_lower_reference_as_personal_reports(group_db):
    for student in group_db.students:
        student.gender = None
    result = build_group_health(group_db.students, [averages(calories=2350, protein=60, fat=65, carbohydrate=340)] * 3, {}, START, END)
    assert result["assessed_students"] == 3
    energy = next(field for field in result["core"] if field["key"] == "calories")
    assert (energy["lower"], energy["upper"], energy["tone"]) == (2115, 2585, "ok")
    assert all(student.gender is None for student in group_db.students)


def test_group_distribution_uses_the_more_lenient_personal_grading(group_db):
    from tests.test_report_assessment import screenshot_content
    scenario = screenshot_content()
    inputs = [{"projection": deepcopy(scenario["meal_projection"])} for _ in group_db.students]
    result = build_group_health(group_db.students, inputs, {}, START, END, assessment_ranges=scenario["report_assessment_ranges"])
    assert {row["level"]: row["count"] for row in result["distribution"]} == {"A": 0, "B": 3, "C": 0, "D": 0}
    fields = {field["key"]: field for field in result["core"]}
    assert fields["fat"]["tone"] == "high" and fields["carbohydrate"]["tone"] == "low"


def test_popular_dishes_composition_and_food_groups_use_real_recognition(group_db):
    first, second, _ = group_db.students
    image, mixed = add_recognition(first)
    mixed.name, mixed.food_groups = "鸡肉配蔬菜", ["禽肉", "蔬菜"]
    add_recognition(first, image=image, dish=mixed)  # Duplicate recognition is one choice.
    add_recognition(second, dish=mixed)
    vegetable = Dish(name="清炒青菜", category="素菜", price=2, food_groups=["蔬菜"])
    db.session.add(vegetable)
    add_recognition(second, hour=18, dish=vegetable)
    result = build_group_health(group_db.students, [averages()] * 3, {}, START, END)
    assert result["dining"]["popular"] == [
        {"id": mixed.id, "name": mixed.name, "count": 2, "food_groups": ["禽肉", "蔬菜"]},
        {"id": vegetable.id, "name": vegetable.name, "count": 1, "food_groups": ["蔬菜"]},
    ]
    assert result["dining"]["varied"] == result["dining"]["popular"][:1]
    assert result["dining"]["tagged"] == result["dining"]["popular"]
    assert result["dining"]["composition"] == [
        {"label": "荤菜", "share": 66.7}, {"label": "素菜", "share": 33.3},
        {"label": "主食", "share": 0}, {"label": "其他", "share": 0},
    ]


def test_grade_dining_shows_recognized_dishes_when_multiple_group_tags_are_missing(group_db):
    first = group_db.students[0]
    _, dish = add_recognition(first)
    summary = build_group_health(group_db.students, [averages()] * 3, {}, START, END)
    assert summary["dining"]["varied"] == []
    with group_db.app.test_request_context():
        html = render_group_html(report_content(summary, "grade"), embed_fonts=False)
    assert "食物组搭配较多的菜品" in html and dish.name in html and "禽肉" in html
    assert "暂无同时标注多个食物组的菜品" in html
    summary["dining"].pop("tagged")  # Older report snapshots only stored popular and varied dishes.
    with group_db.app.test_request_context():
        historical = render_group_html(report_content(summary, "grade"), embed_fonts=False)
    assert dish.name in historical and "禽肉" in historical
    dish.food_groups = []
    db.session.flush()
    summary = build_group_health(group_db.students, [averages()] * 3, {}, START, END)
    with group_db.app.test_request_context():
        html = render_group_html(report_content(summary, "grade"), embed_fonts=False)
    assert dish.name in html and "食物组待补充" in html


def test_previous_snapshot_requires_same_scope_type_dates_and_latest_version(group_db):
    content = report_content()
    content["scope_id"] = group_db.classes[0].id
    previous_start, previous_end = START - timedelta(days=7), END - timedelta(days=7)
    for count, scope, sid, end in [(4, "class", content["scope_id"], previous_end),
                                   (99, "grade", content["scope_id"], previous_end),
                                   (98, "class", group_db.classes[1].id, previous_end),
                                   (97, "class", content["scope_id"], previous_end + timedelta(days=1)),
                                   (5, "class", content["scope_id"], previous_end)]:
        db.session.add(Report(report_type=ReportTypeEnum(f"{scope}_weekly"), target_id=str(sid),
                              period_start=previous_start, period_end=end,
                              content={"health_summary": {"participating_students": count},
                                       "meal_projection": {"avg_nutrients": {"protein": 0, "calories": None}}}))
    db.session.commit()
    comparison = group_period_comparison(content)
    assert comparison["participating_students"] == 5
    assert comparison["nutrients"] == {"protein": 0, "calories": None}
    monthly = group_period_comparison({**content, "period_start": "2026-03-01", "period_end": "2026-03-31"}, "class_monthly")
    assert monthly["period_start"] == "2026-02-01" and monthly["period_end"] == "2026-02-28"
    assert monthly["has_report"] is False


def test_generation_and_legacy_preview_preserve_stored_snapshots(group_db):
    student = group_db.students[0]
    sport(student)
    lunch = {"slot": "lunch", "nutrients": {
        "calories": 1160, "protein": 30, "fat": 32, "carbohydrate": 168, "fiber": 10, "calcium": 320,
    }}
    db.session.add(NutritionLog(student_id=student.id, log_date=START, meal_count=1, nutrient_totals={
        "_quality_version": 3, "_meal_slots": ["lunch"], "_meals": [lunch],
    }))
    db.session.commit()
    generated = NutritionService().generate_group_report("grade", group_db.grade.id, START, END)
    assert generated["health_summary"]["sports"]["practice_count"] == 1
    assert generated["health_summary"]["class_count"] == 2
    assert generated["health_summary"]["core"][0]["value"] == 2900
    stored = deepcopy(generated)
    current = Report(report_type=ReportTypeEnum.grade_weekly, target_id=str(group_db.grade.id),
                     period_start=START, period_end=END, content=generated)
    legacy = Report(report_type=ReportTypeEnum.class_weekly, target_id=str(group_db.classes[0].id),
                    period_start=START, period_end=END, content={**report_content(), "health_summary": {}})
    db.session.add_all([current, legacy])
    db.session.commit()
    sport(student)
    with group_db.app.test_request_context():
        serialized = serialize_group_report(current, include_html=True)
        historical = serialize_group_report(legacy, include_html=True)
    assert serialized["content"]["health_summary"]["sports"]["practice_count"] == 1
    assert current.content == stored
    assert "health_summary" in historical["content"] and not historical["content"]["health_summary"]
    assert "此为历史报告" in historical["content"]["presentation_html"]
    assert "暂无体型统计，请重新生成本期报告" in historical["content"]["presentation_html"]
    assert "period_comparison" not in legacy.content


@pytest.mark.parametrize("scope,cadence", [
    ("class", "weekly"), ("grade", "weekly"), ("class", "monthly"), ("grade", "monthly"), ("campus", "monthly"),
])
def test_png_complete_layout_and_macro_font_characters(group_db, scope, cadence):
    sport(group_db.students[0], kind=10, height=170, weight=58)
    summary = build_group_health(group_db.students, [averages()] * 3, {}, START, END)
    content = report_content(summary, scope)
    assert len(group_report_view(content)["chart"]["points"]) == 6
    content.update(report_type=f"{scope}_{cadence}", scope_name='<script>alert("test")</script>', organization_name="其他学校")
    original = deepcopy(content)
    with patch("app.services.report_presentation._font_css", return_value="") as fonts:
        html = render_group_html(content)
    characters = set(fonts.call_args.args[0])
    assert set("次数不代表运动时长或强度规律早餐家校沟通提醒") <= characters
    period = "周" if cadence == "weekly" else "月"
    assert f"体质健康{period}报" in html and f"较上{period}变化" in html
    assert ('<div class="body-distribution">' in html) == (cadence == "weekly")
    assert "&lt;script&gt;" in html and "<script>" not in html
    assert 'alt="杭州第四中学校徽"' not in html
    with Image.open(io.BytesIO(render_group_png(content))) as image:
        assert image.width == 1600 and 1500 < image.height < 4500
    assert content == original

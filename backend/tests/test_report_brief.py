"""The brief must never infer food habits from nutrient totals or missing data."""

import io
from copy import deepcopy
from math import nextafter

import pytest
from PIL import Image

from app.services.report_assessment import assess_personal_report
from app.services.report_brief import brief_report_view
from app.services.report_exports import render_personal_png
from app.services.report_presentation import render_personal_html
from tests.test_report_presentation import modern_content, report_content
from tests.test_report_assessment import screenshot_content


def assessed_content():
    content = modern_content()
    content.update(age=15, gender="男", organization_name="杭州第四中学江东学校")
    content["meal_projection"]["avg_nutrients"].update(calories=2900, protein=94.5, fat=110, carbohydrate=400, fiber=0, calcium=850)
    return content


def test_brief_uses_same_results_severity_and_continuous_score_without_mutation():
    content = assessed_content()
    content.pop("report_assessment_scoring")
    original = deepcopy(content)
    view = brief_report_view(content)
    assert view["assessment"] == assess_personal_report(content)
    fields = {field["key"]: field for field in view["core"]}
    assert fields["fiber"]["result"] == "0" and fields["fiber"]["tone"] == "low"
    assert fields["protein"]["status"] == "轻微偏高"
    assert fields["calcium"]["result"] == "850" and fields["calcium"]["unit"] == "mg"
    assert fields["calcium"]["status"] == "仅展示"
    assert "cholesterol" not in fields
    assert len(view["core"]) == 6
    assert view["assessment"]["score"] != view["assessment"]["passed_count"] / 5 * 100
    assert any(item["title"] == "控制脂肪供给" for item in view["suggestions"])
    assert "脂肪" in view["summary"] and "膳食纤维" in view["summary"]
    assert content == original


def test_brief_and_detailed_reports_show_b_for_moderate_imbalances():
    content = assessed_content()
    content.pop("report_assessment_scoring")
    scenario = screenshot_content()
    content.update(report_assessment_ranges=scenario["report_assessment_ranges"], meal_projection=scenario["meal_projection"])
    original = deepcopy(content)
    for report_format in ("brief", "detailed"):
        html = render_personal_html(content, report_format=report_format)
        assert "B级 · 基本达标" in html and "C级 · 需改善" not in html
        assert "轻微偏高" in html and "偏低" in html and "偏高" in html
    assert content == original


def test_brief_does_not_invent_food_group_counts_or_habits():
    content = assessed_content()
    html = render_personal_html(content, report_format="brief")
    for unsupported in ("水果次数", "水果摄入次数", "油炸类摄入过多", "早餐摄入达标", "奶类及豆制品摄入适量", "胆固醇", "达标率"):
        assert unsupported not in html
    assert "就餐特征分析" in html and "最喜爱的菜品" in html
    assert "暂无有效菜品识别记录" in html and "暂无可用于排名的菜品记录" in html
    assert "data:image/png;base64," in html and "data:font/woff2;base64," in html
    assessment = assess_personal_report(content)
    assert f'aria-label="营养等级 {assessment["level"]}级 · {assessment["label"]}"' in html
    assert 'fill="#005438">' + assessment["level"] + '</text>' in html
    assert f'综合评分 {assessment["score"]} 分' in html
    assert "score-ring" not in html
    assert "仅展示" not in html and "不参与评级" not in html
    assert 'data-nutrient="calcium"' in html and 'class="metric-label">钙</p>' in html
    assert 'data-nutrient="cholesterol"' not in html
    assert 'aria-hidden="true">Ca</div>' in html


def test_brief_chart_places_period_values_in_reference_bands():
    content = assessed_content()
    content["period_comparison"] = {"has_report": True, "nutrients": {
        "calories": 2500, "protein": 90, "fiber": 23, "fat": 100,
    }}
    chart = brief_report_view(content)["chart"]
    assert [band["label"] for band in chart["bands"]] == ["偏高", "轻微偏高", "正常", "轻微偏低", "偏低"]
    points = {(point["series"], point["index"]): point for point in chart["points"]}
    assert [points["current", index]["status"] for index in range(6)] == ["正常", "轻微偏高", "正常", "偏低", "偏高", "正常"]
    assert points["previous", 0]["status"] == "轻微偏低"
    assert points["previous", 1]["status"] == "正常"
    assert points["previous", 4]["status"] == "轻微偏高"
    assert ("previous", 2) not in points and ("previous", 5) not in points
    for point in points.values():
        band = next(band for band in chart["bands"] if band["label"] == point["status"])
        assert band["y"] < point["y"] < band["y"] + chart["band_height"]
    html = render_personal_html(content, report_format="brief")
    assert "营养参考变化" in html and "查看营养数值" in html
    assert "上周能量：2500 kcal，轻微偏低" in html


def test_senior_brief_chart_uses_individual_thresholds_for_both_periods():
    from tests.test_report_senior_nutrition import reference

    profile, snapshot = reference(sex="女")
    protein = snapshot["nutrients"]["protein"]
    content = {
        "student_profile": profile, "senior_nutrition_reference": snapshot,
        "meal_projection": {"avg_nutrients": {"protein": protein["low_boundary"], "calcium": 1000}},
        "period_comparison": {"nutrients": {"protein": nextafter(protein["low_boundary"], 0), "calcium": 850}},
    }
    points = {(point["series"], point["index"]): point["status"] for point in brief_report_view(content)["chart"]["points"]}
    assert points == {("previous", 1): "偏低", ("current", 1): "轻微偏低",
                      ("previous", 5): "轻微偏低", ("current", 5): "正常"}


def test_favorite_dishes_rank_recognized_choices_after_excluding_rice():
    content = assessed_content()
    choices = [
        {"id": 1, "name": "米饭", "count": 14},
        {"id": 2, "name": "白米饭（小份）", "count": 12},
        {"id": 3, "name": "杂粮饭", "count": 10},
        {"id": 7, "name": "西兰花", "count": 5},
        {"id": 5, "name": "红烧鱼", "count": 5},
        {"id": 4, "name": "番茄炒蛋", "count": 6},
        {"id": 8, "name": "扬州炒饭", "count": 4},
    ]
    composition = [
        {"label": "荤菜", "count": 11, "share": 19.6, "color": "#006442"},
        {"label": "素菜", "count": 5, "share": 8.9, "color": "#54B65B"},
        {"label": "主食", "count": 40, "share": 71.4, "color": "#FF8133"},
        {"label": "其他", "count": 0, "share": 0, "color": "#AAAAB2"},
    ]
    content["dining_features"] = {"dish_choices": choices, "composition": composition, "items": []}
    view = brief_report_view(content)
    assert view["favorite_dishes"] == [choices[5], choices[4], choices[3]]
    assert view["dining_composition"] == composition
    html = render_personal_html(content, report_format="brief")
    section = html.split('<section class="panel dining">')[1].split("</section>")[0]
    assert section.index("就餐特征分析") < section.index("菜品选择占比") < section.index("最喜爱的菜品")
    assert '主食<b class="numeric">71.4%</b>' in section
    favorites = section.split('<ul class="favorite-dishes">')[1].split("</ul>")[0]
    assert "<li><b>红烧鱼</b></li>" in favorites and "次" not in favorites
    assert "白米饭" not in section and "贡献率" not in section

    content["dining_features"] = {"version": 1, "items": [
        {"key": "variety", "evidence": {"top_dishes": [choices[0], choices[5], choices[6]]}},
    ]}
    assert brief_report_view(content)["favorite_dishes"] == [choices[5], choices[6]]
    content["dining_features"] = {"dish_choices": choices[:3], "items": []}
    assert brief_report_view(content)["favorite_dishes"] == []


def test_reports_show_fixed_reference_and_range_for_2391_kcal():
    content = assessed_content()
    content["meal_projection"]["avg_nutrients"]["calories"] = 2391.6
    content["report_nutrient_gains"] = {"calories": 2}
    for report_format in ("brief", "detailed"):
        html = render_personal_html(content, report_format=report_format)
        assert "2391.6" in html and "轻微偏低" in html
        assert "能量参考 2900 kcal/天" in html
        assert "参考 2610–3190 kcal/天" in html
        assert "参考 64.4–96.7 g/天" in html
        assert "不随营养素系数变化" in html


def test_missing_estimates_never_fall_back_to_raw_values_or_create_advice():
    content = assessed_content()
    content["meal_projection"]["avg_nutrients"].update(calories=None, fat=None, fiber=None, calcium=None)
    view = brief_report_view(content)
    assert view["assessment"]["level"] is None
    fields = {field["key"]: field for field in view["core"]}
    assert fields["calories"]["result"] == "—"
    assert fields["fat"]["result"] == "—"
    assert fields["calcium"]["result"] == "—" and fields["calcium"]["status"] == "暂无数据"
    assert not any(item["title"] in ("控制脂肪供给", "补充膳食纤维") for item in view["suggestions"])
    assert view["features"][1]["status"] == "暂无数据"
    assert [item["title"] for item in view["features"]] == ["就餐规律", "选餐多样性", "搭配习惯", "食物选择倾向"]
    html = render_personal_html(content, report_format="brief")
    assert 'aria-label="营养等级待评价"' in html and "综合评分" not in html


def test_old_snapshot_without_projection_preserves_data_but_has_no_student_rating():
    content = report_content()
    view = brief_report_view(content)
    assert view["assessment"]["score"] is None
    assert view["core"][0]["result"] == "2000"
    assert view["core"][-1]["key"] == "calcium" and view["core"][-1]["result"] == "1000"
    assert view["energy"] == []
    assert all(field["tone"] == "unknown" for field in view["core"])
    assert "暂不作营养达标判断" in view["summary"]


@pytest.mark.parametrize("percentages", [
    None, {"fat": 100}, {"fat": -1, "carbohydrate": 86, "protein": 15},
    {"fat": 50, "carbohydrate": 55, "protein": 15}, {"fat": float("nan"), "carbohydrate": 55, "protein": 15},
])
def test_incomplete_or_invalid_energy_samples_never_make_a_chart(percentages):
    content = assessed_content()
    content["energy_summary"] = {"percentages": percentages}
    assert brief_report_view(content)["energy"] == []


def test_monthly_copy_and_safe_names_and_conditional_branding():
    content = assessed_content()
    content.update(report_type="personal_monthly", organization_name="其他学校", student_name='<script>alert("test")</script>')
    html = render_personal_html(content, report_format="brief")
    assert "学生体质健康月报" in html and "本月体育锻炼分析" in html and "较上月变化" in html
    assert "<script>" not in html and "&lt;script&gt;" in html
    assert 'alt="杭州第四中学校徽"' not in html
    assert 'alt="杭州第四中学校徽"' in render_personal_html(assessed_content(), report_format="brief")


def test_brief_png_contains_the_whole_report_and_preserves_detailed_template():
    content = assessed_content()
    with Image.open(io.BytesIO(render_personal_png(content, report_format="brief"))) as image:
        assert image.width == 1600
        assert 1600 < image.height < 4000
    detailed = render_personal_html(content)
    assert "营养变化趋势" in detailed and "用餐记录" in detailed
    assert "学生营养核心指标" not in detailed
    assert 'data-nutrient="cholesterol"' in detailed and 'data-nutrient="calcium"' not in detailed
    assert detailed == render_personal_html(content, report_format="detailed")
    with pytest.raises(ValueError, match="不支持的报告版本"):
        render_personal_html(content, report_format="unknown")

"""Personal health report: nutrition, observed dining and sports evidence."""

import math

from app.nutrition_metadata import NUTRITION_FIELD_LABELS, NUTRITION_FIELD_UNITS
from app.services.report_assessment import assess_personal_report, evaluate_reference_interval, report_nutrient_values
from app.services.report_assessment_scoring import STATUS_LABELS
from app.services.report_reference import LIMITATION, select_reference
from app.services.report_senior_nutrition import senior_status
from app.services.report_dining_features import empty_dining_features
from app.services.report_body import bmi_status, body_coordination_advice, health_advice


ICONS = {"calories": "energy", "protein": "protein", "carbohydrate": "carbohydrate", "fiber": "fiber", "fat": "fat"}
ADVICE = {
    "calories": {"low": ("补足能量供给", "规律安排三餐，适当增加主食和其他食物。"),
                 "high": ("调整能量供给", "合理安排食物份量，关注能量供给。"),
                 "ok": ("保持能量供给", "保持规律用餐和适宜的食物份量。")},
    "protein": {"low": ("补充蛋白质", "适当搭配鱼、肉、蛋和豆制品。"),
                "high": ("调整蛋白质供给", "适当调整鱼、肉、蛋、豆类份量，均衡搭配。"),
                "ok": ("保持蛋白质供给", "延续多样的蛋白质食物搭配。")},
    "fat": {"low": ("合理补充脂肪", "适当搭配坚果、豆类等食物，合理用油。"),
            "high": ("控制脂肪供给", "优先蒸、煮、炖，适量使用烹调油。"),
            "ok": ("保持脂肪供给", "继续合理用油，保持适宜的脂肪供能比例。")},
    "carbohydrate": {"low": ("合理增加主食", "适当增加谷薯类主食，搭配全谷杂粮。"),
                     "high": ("调整主食搭配", "适当调整主食份量，搭配蛋白质食物和蔬菜。"),
                     "ok": ("保持主食搭配", "保持适量主食，注意谷薯类食物多样性。")},
    "fiber": {"low": ("补充膳食纤维", "适当增加全谷物、蔬菜和豆类食物。"),
              "ok": ("保持纤维供给", "继续搭配全谷物、蔬菜和豆类食物。")},
}


CHART_BAND_HEIGHT = 42
CHART_BAND_ORDER = ("high", "slightly_high", "met", "slightly_low", "low")
RICE_NAMES = {"米饭", "白米饭", "白米", "白饭", "大米饭", "香米饭", "杂粮饭", "五谷饭", "糙米饭", "二米饭"}


def _reference_band_chart(core, assessment, previous, reference_table):
    row = select_reference(assessment["profile"], reference_table) or {}
    bands = {key: {"key": key, "label": "正常" if key == "met" else STATUS_LABELS[key], "y": 8 + i * CHART_BAND_HEIGHT}
             for i, key in enumerate(CHART_BAND_ORDER)}
    points, labels = [], []
    for index, field in enumerate(core):
        key = field["key"]
        label = {"x": 76 + index * 54, "text": "碳水" if key == "carbohydrate" else field["label"], "values": {}}
        labels.append(label)
        lower, upper = field.get("lower"), field.get("upper")
        if key == "calcium" and lower is None:
            lower = row.get("calcium")
        reference = (lower + upper) / 2 if lower is not None and upper is not None else lower
        if not reference:
            continue
        for series, value in (("previous", previous.get(key)), ("current", field["value"])):
            if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
                continue
            if field.get("low_boundary") is not None:
                status = senior_status(value, field)
            else:
                status, _ = evaluate_reference_interval(value, lower, upper)
            band = bands[status]
            # Keep the two series visible even when they share a band.
            y = band["y"] + CHART_BAND_HEIGHT // 2 + (-5 if series == "previous" else 5)
            point = {"index": index, "x": label["x"], "y": y, "ratio": round(value / reference * 100, 1),
                     "series": series, "label": field["label"], "value": value, "unit": field["unit"], "status": band["label"]}
            points.append(point)
            label["values"][series] = point
    paths = comparison_paths(points, ("previous", "current"))
    return {"points": points, "paths": paths, "labels": labels, "bands": list(bands.values()), "band_height": CHART_BAND_HEIGHT}


def comparison_paths(points, series_order):
    paths = []
    for series in series_order:
        segment, last = [], -2
        for point in [point for point in points if point["series"] == series]:
            if point["index"] != last + 1 and segment:
                paths.append({"series": series, "points": " ".join(segment)})
                segment = []
            segment.append(f"{point['x']},{point['y']}")
            last = point["index"]
        if segment:
            paths.append({"series": series, "points": " ".join(segment)})
    return paths


def _favorite_dishes(dining, features):
    choices = dining.get("dish_choices")
    if choices is None:
        # Early snapshots only retained the most frequently selected dishes.
        variety = next((item for item in features if item["key"] == "variety"), {})
        choices = variety.get("evidence", {}).get("top_dishes", [])
    dishes = []
    for dish in choices:
        name = dish["name"].replace("（", "(").partition("(")[0].strip()
        if name not in RICE_NAMES:
            dishes.append(dish)
    return sorted(dishes, key=lambda dish: (-dish["count"], dish["id"]))[:3]


def brief_report_view(content):
    assessment = assess_personal_report(content)
    by_key = {field["key"]: {
        **field, "result": f"{round(field['value'], 1):g}" if field["value"] is not None else "—",
        "icon": ICONS.get(field["key"]),
    } for field in assessment["fields"]}
    if "calcium" not in by_key:
        calcium = report_nutrient_values(content).get("calcium")
        by_key["calcium"] = {
            "key": "calcium", "label": NUTRITION_FIELD_LABELS["calcium"], "unit": NUTRITION_FIELD_UNITS["calcium"],
            "value": calcium, "result": f"{calcium:g}" if calcium is not None else "—",
            "tone": "unknown", "status": "仅展示" if calcium is not None else "暂无数据", "icon": None,
        }
    core = [by_key[key] for key in ("calories", "protein", "carbohydrate", "fiber", "fat", "calcium")]
    assessed = [field for field in core if field["tone"] != "unknown"]
    passed = [field["label"] for field in assessed if field["tone"] == "ok"]
    focus = [field for field in assessed if field["tone"] in ("low", "high")]
    parts = []
    if passed:
        parts.append("、".join(passed) + "达标")
    if focus:
        parts.append("、".join(field["label"] + field["status"] for field in focus))
    if len(assessed) < assessment["reference_count"]:
        parts.append("部分指标待评价" if assessed else "当前资料不足，暂不作营养达标判断")
    summary = "；".join(parts) + "。"
    dining = content.get("dining_features") or empty_dining_features()
    features = dining["items"]
    suggestions = []
    for field in focus + [field for field in assessed if field["tone"] == "ok"]:
        advice = ADVICE.get(field["key"], {}).get(field["tone"])
        if advice:
            suggestions.append({"icon": "cooking-pot" if field["key"] == "fat" else field["icon"],
                                "title": advice[0], "text": advice[1]})
    if not assessment["level"]:
        suggestions.insert(0, {"icon": "fiber", "title": "补充评价资料", "text": assessment["reason"] + "，补充后再评价。"})
    suggestions = suggestions[:4]
    suggestions.insert(0, {"icon": "breakfast", "title": "合理安排早餐", "text": "规律安排早餐，关注每日三餐搭配。"})
    # Use the stored common-sample energy distribution, never independent nutrient averages.
    energy = []
    percentages = (content.get("energy_summary") or {}).get("percentages")
    if isinstance(percentages, dict):
        keys = ("carbohydrate", "fat", "protein")
        values = [percentages.get(key) for key in keys]
        if all(isinstance(value, (float, int)) and 0 <= value <= 100 for value in values) and abs(sum(values) - 100) < .1:
            offset = 0
            for key, value, color in zip(keys, values, ("#F58A16", "#147A49", "#1764CE")):
                energy.append({"label": by_key[key]["label"], "value": value, "color": color,
                               "dash": value * 2.7646, "offset": -offset * 2.7646})
                offset += value
    organization = content.get("organization_name") or "校园膳食营养监测"
    sports = content.get("sports") or {}
    comparison = content.get("period_comparison") or {}
    monthly = content.get("report_type") == "personal_monthly"
    period_label, previous_label = ("本月", "上月") if monthly else ("本周", "上周")
    stats = content.get("meal_statistics") or {}
    current_meals, old_meals = stats.get("meal_count"), comparison.get("meal_count")
    meal_delta = current_meals - old_meals if current_meals is not None and old_meals is not None else None
    meal_counts = {}
    for slot in ("breakfast", "lunch", "dinner"):
        count = sum(record["slot"] == slot for record in stats["records"]) if "records" in stats else None
        meal_counts[slot] = stats.get(f"{slot}_count", count)
    energy_value = sports.get("run_energy_kcal")
    run_energy_text = f"{energy_value:g}" if isinstance(energy_value, (int, float)) else "—"
    highlights = [{"title": f"{period_label}参与锻炼所有次数：{sports.get('practice_count', '—')} 次",
                   "text": f"估算阳光跑消耗：{run_energy_text} 千卡"}]
    if passed:
        highlights.append({"title": "、".join(passed) + "达到参考水平", "text": "继续保持均衡搭配。"})
    if sports.get("practice_count"):
        text = f"较{previous_label}增加 {sports['practice_delta']} 次。" if sports.get("previous_has_records") and sports.get("practice_delta", 0) > 0 else "保持参与，逐步形成运动习惯。"
        highlights.append({"title": f"参与 {sports['project_count']} 类运动项目", "text": text})
    if len(highlights) < 3:
        variety = next((item for item in features if item["key"] == "variety"), {})
        unique = (variety.get("evidence") or {}).get("unique_dishes")
        if unique:
            highlights.append({"title": f"选过 {unique} 种菜品", "text": "继续尝试多样食物。"})
    if not highlights:
        highlights.append({"title": "持续记录，关注成长", "text": "补充就餐与体育记录后，可查看个人亮点。"})
    health_suggestions = [item for item in suggestions if item["icon"] != "breakfast"][:1] + [suggestions[0]]
    health_suggestions += health_advice(content)
    family = [{"icon": "cooking-pot", "title": "家中餐食合理用油", "text": "优先蒸、煮、炖，适量使用烹调油。"},
              {"icon": "fiber", "title": "家校互补", "text": "家庭用餐搭配蔬菜、全谷及奶豆类食物。"}]
    if content.get("advice_snapshot"):
        from app.services.report_advice import snapshot_items
        suggestions = snapshot_items(content, "diet")
        health_suggestions = snapshot_items(content, "diet", "sports")
        family = snapshot_items(content, "family")
    if (content.get("advice_snapshot") or {}).get("version") != 2:
        health_suggestions.append({"icon": "family", "title": "饮食运动协同",
                                   "text": body_coordination_advice(content.get("body_assessment"))})
        family.append({"icon": "family", "title": "一起关注饮食与运动",
                       "text": "结合其他餐食及家庭用餐，陪伴孩子规律运动"})
    return {"core": core, "assessment": assessment, "summary": summary, "energy": energy,
            "structure": [by_key[key] for key in ("carbohydrate", "protein", "fat", "fiber")],
            "features": features, "suggestions": suggestions, "health_suggestions": health_suggestions, "family": family,
            "sports": sports, "comparison": comparison, "meal_delta": meal_delta, "meal_counts": meal_counts,
            "chart": _reference_band_chart(core, assessment, comparison.get("nutrients") or {}, content.get("reference_table") or None),
            "dining_composition": dining.get("composition") or [], "favorite_dishes": _favorite_dishes(dining, features),
            "highlights": highlights[:3], "bmi_status": bmi_status(content.get("body_assessment")),
            "period_label": period_label, "previous_label": previous_label,
            "next_summary": "；".join(item["title"] for item in suggestions) + "。" if suggestions else "",
            "limitations": LIMITATION,
            "organization": organization, "school_emblem": "杭州第四中学" in organization or "杭州四中" in organization}

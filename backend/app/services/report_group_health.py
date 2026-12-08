"""Anonymous health summaries for class and grade report snapshots."""

from collections import Counter, defaultdict
from datetime import date, timedelta
import math

from app.models import Report
from app.nutrition_metadata import NUTRITION_FIELD_LABELS, NUTRITION_FIELD_UNITS
from app.services.report_assessment import assess_personal_report, report_nutrient_values, student_reference_profile
from app.services.report_assessment_scoring import SCORING_SNAPSHOT_KEY, STATUS_LABELS
from app.services.report_senior_nutrition import SENIOR_REFERENCE_KEY
from app.services.report_brief import ICONS, comparison_paths
from app.services.report_dining_features import period_dining_features
from app.services.report_health import period_health_context, previous_report_period
from app.services.report_meals import observed_meal_pairs
from app.services.report_reference import select_reference

KEYS = ("calories", "protein", "carbohydrate", "fiber", "fat", "calcium")
LEVELS = (("A", "达标良好", "#008457"), ("B", "基本达标", "#8BD87E"), ("C", "需改善", "#FFD23F"), ("D", "重点关注", "#FF6336"))


def _mean(values):
    values = [value for value in values if value is not None]
    return round(sum(values) / len(values), 1) if values else None


def _fields(samples):
    fields = []
    includes_senior = any(sample["uses_senior_model"] for sample in samples)
    for key in KEYS:
        measured = [sample for sample in samples if sample["values"].get(key) is not None]
        value = _mean(sample["values"][key] for sample in measured)
        bounds = [sample["fields"].get(key, {}) for sample in measured]
        valid = bool(bounds) and all(field.get("lower") is not None for field in bounds)
        lower = sum(field["lower"] for field in bounds) / len(bounds) if valid else None
        upper = (sum(field["upper"] for field in bounds) / len(bounds)
                 if valid and all(field.get("upper") is not None for field in bounds) else None)
        calcium_references = [sample["calcium_reference"] for sample in measured] if key == "calcium" else []
        chart_reference = _mean(calcium_references) if calcium_references and all(value is not None for value in calcium_references) else None
        compared_value = sum(sample["values"][key] for sample in measured) / len(measured) if valid else None
        if valid and not includes_senior:
            lower, upper, compared_value = round(lower, 1), round(upper, 1) if upper is not None else None, value
        tone = ("unknown" if compared_value is None else "low" if compared_value < lower else
                "high" if upper is not None and compared_value > upper else "ok")
        reference = (f"{round(lower, 1):g}–{round(upper, 1):g}" if upper is not None else f"≥{round(lower, 1):g}") if lower is not None else ""
        fields.append({"key": key, "label": NUTRITION_FIELD_LABELS[key], "unit": NUTRITION_FIELD_UNITS[key],
                       "value": value, "result": f"{value:g}" if value is not None else "—", "count": len(measured),
                       "lower": lower, "upper": upper, "reference": reference, "chart_reference": chart_reference, "icon": ICONS.get(key), "tone": tone,
                       "status": "暂无数据" if value is None else {"ok": "正常", "low": "偏低", "high": "偏高", "unknown": "参考供给"}[tone]})
        if includes_senior:
            counts = Counter(field["status_key"] for field in bounds if field.get("status_key") is not None)
            assessed = sum(counts.values())
            fields[-1].update(status_counts={status: counts[status] for status in STATUS_LABELS},
                              assessed_count=assessed, passed_count=counts["met"],
                              pass_rate=round(counts["met"] / assessed * 100, 1) if assessed else None,
                              above_ul_count=sum(field.get("above_ul", False) for field in bounds))
    return fields


def group_period_comparison(content, report_type=None):
    start, end = date.fromisoformat(content["period_start"]), date.fromisoformat(content["period_end"])
    previous_start, previous_end, personal_type = previous_report_period(start, end, report_type)
    kind = f"{content['scope_type']}_{personal_type.split('_')[1]}"
    previous = Report.query.filter_by(report_type=kind, target_id=str(content["scope_id"]),
                                      period_start=previous_start, period_end=previous_end).order_by(Report.created_at.desc(), Report.id.desc()).first()
    old = (previous.content or {}) if previous else {}
    health = old.get("health_summary") or {}
    return {"has_report": previous is not None, "period_start": previous_start.isoformat(), "period_end": previous_end.isoformat(),
            "participating_students": health.get("participating_students"), "nutrients": report_nutrient_values(old)}


def _student_samples(students, projections, end, assessment_rules, senior_references):
    samples = []
    for student, projection in zip(students, projections):
        profile = student_reference_profile(student, end)
        senior = senior_references.get(student.id)
        content = {"period_end": end.isoformat(), "student_profile": profile, **assessment_rules, "meal_projection": projection}
        if senior:
            content[SENIOR_REFERENCE_KEY] = senior
        assessment = assess_personal_report(content)
        reference = select_reference(profile) or {}
        samples.append({"class_id": student.class_id, "values": report_nutrient_values(content, for_assessment=bool(senior)),
                        "level": assessment["level"], "fields": {field["key"]: field for field in assessment["fields"]},
                        "uses_senior_model": bool(senior),
                        "calcium_reference": senior["nutrients"]["calcium"]["lower"] if senior else reference.get("calcium")})
    return samples


def _breakfast_threshold(start, end, monthly):
    if not monthly:
        return 2
    weekdays = sum((start + timedelta(days=offset)).weekday() < 5 for offset in range((end - start).days + 1))
    return weekdays * 2 // 5


def _meal_advice_metrics(samples, attendance, threshold):
    observed = [observed_meal_pairs(stats) for stats in attendance.values()]
    fat = [sample["fields"]["fat"]["tone"] for sample in samples if sample["fields"]["fat"]["tone"] in ("low", "ok", "high")]
    levels = [sample["level"] for sample in samples if sample["level"] in ("A", "B", "C", "D")]
    return {"assessed_students": len(levels), "cd_count": sum(level in ("C", "D") for level in levels),
            "d": levels.count("D") if levels else None, "fat": fat.count("high") if fat else None,
            "breakfast": sum(bool(pairs) and sum(slot == "breakfast" for _, slot in pairs) <= threshold for pairs in observed)
            if any(observed) else None}


def _group_advice_metrics(health, participants, previous_participants, scope, samples, attendance, threshold,
                          previous_samples, previous_attendance, previous_threshold):
    source_prefix = "run_" if scope == "grade" else ""
    sources = {period: set().union(*(item["sport_sources"][f"{source_prefix}{period}"] for item in health.values()))
               for period in ("current", "previous")}
    # Two periods must have evidence from the same connected sports feeds.
    sports_comparable = bool(sources["current"]) and sources["current"] == sources["previous"]
    if scope == "grade":
        run_energy = {}
        if sports_comparable:
            for period, prefix in (("current", ""), ("previous", "previous_")):
                runners = [item["sports"] for item in health.values() if item["sports"][f"{prefix}run_attempt_count"]]
                if runners and all(sport[f"{prefix}run_energy_complete"] for sport in runners):
                    run_energy[period] = round(sum(sport[f"{prefix}run_energy_kcal"] for sport in runners), 1)
        return {"run_energy": run_energy}

    current = _meal_advice_metrics(samples, attendance, threshold)
    previous = _meal_advice_metrics(previous_samples, previous_attendance, previous_threshold)
    if sports_comparable:
        current.update(participants=participants, unrecorded=len(health) - participants)
        previous.update(participants=previous_participants, unrecorded=len(health) - previous_participants)
    return {"current": current, "previous": previous, "breakfast_threshold": threshold}


def build_group_health(students, student_averages, attendance, start, end, *, assessment_ranges=None, assessment_scoring=None,
                       advice_scope=None, previous_meals=None, previous_projections=(), health=None,
                       senior_references=None, previous_senior_references=None):
    requests = [(student.id, student.id, start, end) for student in students]
    if health is None:
        health = period_health_context(requests, include_sport_sources=advice_scope in ("class", "grade"))
    else:
        health = {student.id: health[student.id] for student in students}
    dining = period_dining_features(requests)
    assessment_rules = {"report_assessment_ranges": assessment_ranges}
    if assessment_scoring is not None:
        assessment_rules[SCORING_SNAPSHOT_KEY] = assessment_scoring
    samples = _student_samples(students, [average["projection"] for average in student_averages], end, assessment_rules, senior_references or {})
    previous_start, previous_end, personal_type = previous_report_period(start, end)
    monthly = personal_type == "personal_monthly"
    breakfast_threshold = _breakfast_threshold(start, end, monthly)
    counts = Counter(sample["level"] for sample in samples)
    assessed = sum(counts[level] for level, _, _ in LEVELS)
    distribution = [{"level": level, "label": label, "color": color, "count": counts[level],
                     "percentage": round(counts[level] * 100 / assessed, 1) if assessed else 0} for level, label, color in LEVELS]
    projects, old_projects = Counter(), Counter()
    participants = previous_participants = new_participants = unrecorded = dining_participants = 0
    run_distance = run_energy = run_count = run_energy_count = 0
    meal_slots = Counter()
    focus = Counter()
    body_distribution = Counter()
    composition, choices = Counter(), {}
    for student, sample in zip(students, samples):
        sport = health[student.id]["sports"]
        run_distance += sport["run_distance_m"]
        run_count += sport["run_count"]
        run_energy_count += sport["run_energy_count"]
        if sport["run_energy_kcal"] is not None:
            run_energy += sport["run_energy_kcal"]
        practiced = sport["practice_count"] > 0
        practiced_before = sport["previous_practice_count"] > 0
        participants += practiced
        previous_participants += practiced_before
        new_participants += practiced and not practiced_before
        unrecorded += not practiced
        focus["fat_high"] += sample["fields"]["fat"]["tone"] == "high"
        # Only directly observed meals support a breakfast participation claim.
        observed = observed_meal_pairs(attendance.get(student.id, {}))
        meal_slots.update(slot for _, slot in observed if slot in ("breakfast", "lunch", "dinner"))
        dining_participants += bool(observed)
        focus["breakfast_low"] += bool(observed) and sum(slot == "breakfast" for _, slot in observed) <= breakfast_threshold
        body_distribution[health[student.id]["body_assessment"]["category"]] += 1
        focus["nutrition_and_sports"] += sample["level"] == "D" and not practiced
        for project in sport["projects"]:
            projects[project["sport_type"]] += project["count"]
        # Per-person previous totals are complete, including projects absent this period.
        old_projects["total"] += sport["previous_practice_count"]
        features = dining[student.id]
        for row in features.get("composition", []):
            composition[row["label"]] += row["count"]
        for dish in features.get("dish_choices", []):
            choice = choices.setdefault(dish["id"], {**dish, "count": 0})
            choice["count"] += dish["count"]
    from app.services.sport_ingestion_service import SPORT_NAMES
    total, old_total = sum(projects.values()), old_projects["total"]
    ranked = [{"name": SPORT_NAMES.get(key, f"项目 {key}"), "count": count}
              for key, count in sorted(projects.items(), key=lambda item: (-item[1], item[0]))[:3]]
    previous_has_records = any(item["sports"]["previous_has_records"] for item in health.values())
    by_class = defaultdict(list)
    for sample in samples:
        if sample["class_id"] is not None:
            by_class[sample["class_id"]].append(sample)
    class_fields = [_fields(items) for items in by_class.values()]
    achievement = []
    for index, key in enumerate(KEYS):
        eligible = [fields[index] for fields in class_fields if fields[index]["tone"] != "unknown"]
        passed = sum(field["tone"] == "ok" for field in eligible)
        achievement.append({"key": key, "label": NUTRITION_FIELD_LABELS[key], "passed": passed,
                            "assessed": len(eligible), "total": len(by_class), "rate": round(passed / len(eligible) * 100, 1) if eligible else None})
    selection_count = sum(composition.values())
    advice_metrics = {}
    if advice_scope in ("class", "grade"):
        previous_samples = _student_samples(students, previous_projections, previous_end, assessment_rules, previous_senior_references or {})
        advice_metrics = _group_advice_metrics(health, participants, previous_participants, advice_scope, samples, attendance,
                                               breakfast_threshold, previous_samples, previous_meals or {},
                                               _breakfast_threshold(previous_start, previous_end, monthly))
    return {"version": 1, "core": _fields(samples), "distribution": distribution, "assessed_students": assessed,
            "advice_metrics": advice_metrics,
            "body_distribution": dict(body_distribution),
            "unassessed_students": len(students) - assessed, "class_count": len(by_class), "class_achievement": achievement,
            "participating_students": dining_participants,
            "meal_slot_counts": {slot: meal_slots[slot] for slot in ("breakfast", "lunch", "dinner")},
            "sports": {"practice_count": total, "previous_practice_count": old_total,
                       "practice_delta": total - old_total if previous_has_records else None,
                       "previous_has_records": previous_has_records, "participants": participants,
                       "previous_participants": previous_participants, "new_participants": new_participants,
                       "unrecorded_students": unrecorded,
                       "run_distance_m": round(run_distance, 1), "run_energy_kcal": round(run_energy, 1) if run_energy_count or not run_count else None,
                       "run_count": run_count, "run_energy_count": run_energy_count,
                       "top_projects": ranked, "other_count": total - sum(row["count"] for row in ranked)},
            "focus": [{"label": "脂肪供给偏高", "count": focus["fat_high"], "icon": "fat"},
                      {"label": f"早餐记录不多于{breakfast_threshold}次", "count": focus["breakfast_low"], "icon": "breakfast"},
                      {"label": "未见体育练习记录", "count": unrecorded, "icon": "running"},
                      {"label": "营养D级且未见练习记录", "count": focus["nutrition_and_sports"], "icon": "family"}],
            "dining": {"composition": [{"label": label, "share": round(count * 100 / selection_count, 1)} for label, count in composition.items()] if selection_count else [],
                       "popular": sorted(choices.values(), key=lambda item: (-item["count"], item["id"]))[:3],
                       "varied": sorted([item for item in choices.values() if len(item["food_groups"]) >= 2],
                                        key=lambda item: (-len(item["food_groups"]), -item["count"], item["id"]))[:3],
                       "tagged": sorted([item for item in choices.values() if item["food_groups"]],
                                        key=lambda item: (-len(item["food_groups"]), -item["count"], item["id"]))[:3]}}


def _comparison_chart(core, previous):
    points = []
    for index, field in enumerate(core):
        lower, upper = field.get("lower"), field.get("upper")
        reference = (lower + upper) / 2 if lower is not None and upper is not None else lower
        if field["key"] == "calcium":
            reference = field.get("chart_reference", reference)
        if not reference:
            continue
        for series, value in (("current", field["value"]), ("previous", previous.get(field["key"]))):
            if type(value) in (int, float) and math.isfinite(value) and value >= 0:
                points.append({"index": index, "x": 42 + index * 57, "ratio": round(value / reference * 100, 1),
                               "series": series, "label": field["label"], "value": value, "unit": field["unit"]})
    ceiling = max(150, max((point["ratio"] for point in points), default=0))
    ceiling = (int(ceiling / 50) + 1) * 50
    for point in points:
        point["y"] = round(232 - point["ratio"] / ceiling * 200, 1)
    return {"points": points, "paths": comparison_paths(points, ("current", "previous")),
            "labels": [{"x": 42 + i * 57, "text": "碳水" if field["key"] == "carbohydrate" else field["label"]} for i, field in enumerate(core)],
            "ticks": [{"value": round(ceiling * i / 4), "y": 232 - i * 50} for i in range(5)],
            "reference_y": round(232 - 100 / ceiling * 200, 1)}


def group_report_view(content):
    from app.services.report_advice import snapshot_items
    from app.services.report_body import group_coordination_advice
    summary = content.get("health_summary") or {}
    core = summary.get("core")
    if core is None:
        values = report_nutrient_values(content)
        core = [{"key": key, "label": NUTRITION_FIELD_LABELS[key], "unit": NUTRITION_FIELD_UNITS[key], "icon": ICONS.get(key),
                 "value": values.get(key), "result": f"{values[key]:g}" if values.get(key) is not None else "—",
                 "tone": "unknown", "status": "参考供给" if values.get(key) is not None else "暂无数据", "reference": ""} for key in KEYS]
    previous = content.get("period_comparison") or {}
    monthly = content.get("report_type", "").endswith("_monthly")
    organization = content.get("organization_name") or "校园膳食营养监测"
    distribution = [dict(row) for row in summary.get("distribution", [])]
    offset = 0
    for row in distribution:
        row.update(dash=row["percentage"] * 4.3982, offset=-offset * 4.3982)
        angle = math.radians(-90 + (offset + row["percentage"] / 2) * 3.6)
        row.update(x=round(160 + math.cos(angle) * 91, 1), y=round(160 + math.sin(angle) * 91, 1))
        offset += row["percentage"]
    body_counts = summary.get("body_distribution")
    body_distribution = None
    if body_counts is not None:
        counts = {"thinness": body_counts.get("thinness", 0), "reference": body_counts.get("reference", 0),
                  "overweight": body_counts.get("overweight", 0) + body_counts.get("obesity", 0)}
        body_distribution = {"counts": counts, "assessed": sum(counts.values()), "unassessed": body_counts.get("unknown", 0)}
    chart = _comparison_chart(core, previous.get("nutrients") or {})
    current, old = summary.get("participating_students"), previous.get("participating_students")
    concerns = [field["label"] + field["status"] for field in core if field["tone"] in ("low", "high")]
    conclusion = "；".join(concerns) + "。" if concerns else "各项已评价指标处于参考范围，继续保持多样搭配。" if any(field["tone"] == "ok" for field in core) else "当前评价资料不足，补充营养记录后持续观察。"
    sports = summary.get("sports") or {}
    period_label, previous_label = ("本月", "上月") if monthly else ("本周", "上周")
    sports_observation = f"{period_label} {sports.get('participants', '—')} 人有体育记录，累计 {sports.get('practice_count', '—')} 次"
    difference = sports.get("practice_delta") if sports.get("previous_has_records") else None
    if difference is None:
        sports_observation += f"，暂无{previous_label}对比。"
    elif difference:
        sports_observation += f"，较{previous_label}{'增加' if difference > 0 else '减少'} {abs(difference)} 次。"
    else:
        sports_observation += f"，与{previous_label}持平。"
    top = (sports.get("top_projects") or [])[:1]
    if top:
        sports_observation += f"{top[0]['count']} 次，{top[0]['name']}为记录最多的项目。"
    slots = summary.get("meal_slot_counts") or {}
    if sum(slots.values()):
        slot_name = {"breakfast": "早餐", "lunch": "午餐", "dinner": "晚餐"}
        most_recorded = max(slot_name, key=lambda slot: slots.get(slot, 0))
        diet_observation = (f"{period_label} {summary.get('participating_students', 0)} 人有直接就餐记录，"
                            f"早餐 {slots.get('breakfast', 0)} 次、午餐 {slots.get('lunch', 0)} 次、晚餐 {slots.get('dinner', 0)} 次；"
                            f"{slot_name[most_recorded]}记录最多，结合其他餐食持续观察三餐规律。")
    elif slots:
        diet_observation = f"{period_label}暂无直接就餐记录，暂不能判断三餐规律。"
    else:
        diet_observation = conclusion
    return {"summary": summary, "core": core, "chart": chart, "distribution": distribution, "body_distribution": body_distribution,
            "status_labels": STATUS_LABELS, "includes_senior": bool(content.get("senior_nutrition_model")),
            "advice": snapshot_items(content),
            "period_label": period_label, "previous_label": previous_label,
            "cadence": "月报" if monthly else "周报", "scope_label": {"class": "班级", "grade": "年级", "campus": "校区"}[content["scope_type"]],
            "organization": organization, "school_emblem": "杭州第四中学" in organization or "杭州四中" in organization,
            "sports": sports, "dining": summary.get("dining") or {}, "comparison": previous,
            "participating_students": current, "participation_delta": current - old if current is not None and old is not None else None,
            "conclusion": conclusion, "sports_observation": sports_observation, "diet_observation": diet_observation,
            "coordination_advice": group_coordination_advice(),
            "fat_contributors": (content.get("group_analysis") or {}).get("fat_contributors", {}).get("items", [])[:2]}

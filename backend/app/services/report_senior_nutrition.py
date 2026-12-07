"""Hangzhou No. 4 High School's age-17 nutrition references and scoring."""

from datetime import date
from decimal import Decimal
import math

from app.nutrition_metadata import NUTRITION_FIELD_LABELS, NUTRITION_FIELD_UNITS
from app.services.report_assessment_scoring import STATUS_LABELS

SENIOR_REFERENCE_KEY = "senior_nutrition_reference"
SENIOR_WEIGHTS_CONFIG_KEY = "REPORT_SENIOR_NUTRIENT_WEIGHTS"
SENIOR_WEIGHTS_KEY = "report_senior_nutrient_weights"
DEFAULT_SENIOR_WEIGHTS = {"calories": 21, "protein": 21, "carbohydrate": 20, "fat": 14, "calcium": 14, "fiber": 10}
SENIOR_KEYS = tuple(DEFAULT_SENIOR_WEIGHTS)
CALCIUM_UL = 2000
PENALIZE_HIGH = frozenset(("calories", "fat", "carbohydrate"))


def validate_senior_weights(value):
    if not isinstance(value, dict) or value.keys() != DEFAULT_SENIOR_WEIGHTS.keys():
        raise ValueError("须填写高中营养报告的全部六项权重")
    for key, weight in value.items():
        if type(weight) is not int or not 4 <= weight <= 100:
            raise ValueError(f"{NUTRITION_FIELD_LABELS[key]}权重须为至少 4 分的整数")
    if sum(value.values()) != 100:
        raise ValueError("高中营养报告六项权重合计须为 100 分")
    return dict(value)


def get_senior_weights(config):
    try:
        return validate_senior_weights(config.get(SENIOR_WEIGHTS_CONFIG_KEY))
    except ValueError:
        return dict(DEFAULT_SENIOR_WEIGHTS)


def is_senior_profile(profile):
    stage = profile.get("stage_type")
    return stage == "senior" or (stage in (None, "other") and bool(profile.get("senior_grade")))


def _bands(lower, upper, *, low=None, ul=None):
    return {
        "low_boundary": low if low is not None else lower * .9,
        "lower": lower,
        "upper": upper,
        "high_boundary": upper * 1.1 if upper is not None else None,
        "ul": ul,
    }


def senior_reference(profile, measurements, *, weights, grade_min_scores):
    """Freeze the reference independently of meals and current runtime settings."""
    result = {"version": 1, "age": 17, "energy": None, "measurement": None,
              "weights": dict(weights), "grade_min_scores": dict(grade_min_scores),
              "nutrients": {"calcium": _bands(1000, None, low=800, ul=CALCIUM_UL), "fiber": _bands(25, 30)}}
    sex = profile.get("gender")
    height, weight = measurements.get("height") or {}, measurements.get("weight") or {}
    height_cm, weight_kg = height.get("value"), weight.get("value")
    if not all(type(value) in (int, float) and math.isfinite(value) and value > 0 for value in (height_cm, weight_kg)):
        return result
    if not height.get("date") or height["date"] != weight.get("date"):
        return result
    try:
        day = date.fromisoformat(height["date"])
    except (TypeError, ValueError):
        return result
    height_squared = (Decimal(str(height_cm)) / 100) ** 2
    measured_weight = Decimal(str(weight_kg))
    bmi = float(measured_weight / height_squared)
    if not math.isfinite(bmi) or bmi <= 0:
        return result
    measurement = {"date": day.isoformat(), "height_cm": height_cm, "weight_kg": weight_kg, "bmi": bmi,
                   "category": None, "calculation_weight_kg": None, "uses_target_weight": False}
    result["measurement"] = measurement
    if sex not in ("男", "女"):
        return result

    male = sex == "男"
    thin = Decimal("17.7" if male else "17.2")
    overweight = Decimal("23.7" if male else "23.8")
    target_weight = overweight * height_squared
    category = ("obesity" if measured_weight >= Decimal("27.6") * height_squared else
                "overweight" if measured_weight >= target_weight else
                "thinness" if measured_weight <= thin * height_squared else "reference")
    uses_target = category in ("overweight", "obesity")
    calculation_weight = float(target_weight if uses_target else measured_weight)
    measurement.update(category=category, calculation_weight_kg=calculation_weight, uses_target_weight=uses_target)
    energy = (2900 if male else 2350) * (calculation_weight / (60 if male else 50)) ** .75
    protein = (1.25 if male else 1.20) * calculation_weight
    result["energy"] = energy
    result["nutrients"].update(
        calories=_bands(.90 * energy, 1.10 * energy),
        protein=_bands(protein, 1.20 * protein, low=protein * (.80 if male else 50 / 60)),
        fat=_bands(.20 * energy / 9, .30 * energy / 9),
    )
    carb_upper = .65 * energy / 4
    if carb_upper >= 150:
        result["nutrients"]["carbohydrate"] = _bands(max(150, .50 * energy / 4), carb_upper, low=150)
    return result


def senior_status(value, bounds):
    if value is None or bounds is None:
        return None
    if value < bounds["low_boundary"]:
        return "low"
    if value < bounds["lower"]:
        return "slightly_low"
    if bounds["upper"] is None or value <= bounds["upper"]:
        return "met"
    return "slightly_high" if value <= bounds["high_boundary"] else "high"


def _points(key, status, weight, value):
    if status is None:
        return None
    if value == 0:
        return 0
    if status in ("slightly_high", "high") and key not in PENALIZE_HIGH:
        return weight
    low = weight // 4
    return {"low": low, "slightly_low": weight - low, "met": weight,
            "slightly_high": weight - low, "high": low}[status]


def senior_fields(values, reference):
    fields = []
    for key in SENIOR_KEYS:
        value, bounds = values.get(key), reference["nutrients"].get(key)
        status = senior_status(value, bounds)
        lower, upper = (bounds["lower"], bounds["upper"]) if bounds else (None, None)
        label = "" if lower is None else f"≥{lower:.1f}" if upper is None else f"{lower:.1f}–{upper:.1f}"
        tone = {"met": "ok", "slightly_low": "low", "slightly_high": "high"}.get(status, status or "unknown")
        weight = reference["weights"][key]
        ul = bounds["ul"] if bounds else None
        fields.append({
            "key": key, "label": NUTRITION_FIELD_LABELS[key], "unit": NUTRITION_FIELD_UNITS[key],
            "value": value, "lower": lower, "upper": upper, "tone": tone, "status_key": status,
            "status": STATUS_LABELS[status] if status else "暂无数据" if value is None else "待评价",
            "reference": label, "score": _points(key, status, weight, value), "weight": weight,
            "low_boundary": bounds["low_boundary"] if bounds else None,
            "high_boundary": bounds["high_boundary"] if bounds else None,
            "above_ul": bool(ul is not None and value is not None and value > ul),
        })
    return fields

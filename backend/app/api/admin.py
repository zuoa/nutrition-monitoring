import json
import logging
import os
import tempfile
import time
import base64
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from flask import Blueprint, current_app, request, send_file
from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError
from app import db
from app.services.user_management import validate_user_changes
from app.models import Department, User, Student, RoleEnum, Dish, DishSampleImage, EmbeddingStatusEnum, VideoSource, Report, ReportTypeEnum, TaskLog
from app.models.menu import RECOGNITION_MENU_SCOPES, get_meal_slot_keys, get_meal_slots, normalize_recognition_menu_scope
from app.services.candidate_dishes import normalize_fixed_candidate_meal_slots
from app.services.local_model_manager import (
    DINOV3_MODEL_TYPE,
    EMBEDDING_MODEL_TYPE,
    RERANKER_MODEL_TYPE,
    SIGLIP2_MODEL_TYPE,
    MODEL_VARIANTS,
    get_local_model_spec,
    has_model_variants,
    is_managed_model_ready,
    is_local_model_ready,
)
from app.services.inference_client import (
    InferenceServiceError,
    make_detector_client,
    make_retrieval_client,
    make_retrieval_control_client,
)
from app.services.recognition_modes import is_local_recognition_mode
from app.services.runtime_config import get_effective_config
from app.services.match_windows import normalize_match_window_stages, validate_match_window_stages
from app.services.runtime_config import persist_runtime_overrides
from app.services.report_nutrient_gains import get_report_nutrient_gains, validate_report_nutrient_gains
from app.services.report_assessment_ranges import get_report_assessment_ranges, validate_report_assessment_ranges
from app.services.report_assessment_scoring import (
    SCORING_CONFIG_KEY, SCORING_SNAPSHOT_KEY, get_report_assessment_scoring, validate_report_assessment_scoring,
)
from app.services.report_senior_nutrition import (
    SENIOR_WEIGHTS_CONFIG_KEY, SENIOR_WEIGHTS_KEY, get_senior_weights, validate_senior_weights,
)
from app.services.report_advice import (
    RULES_CONFIG_KEY, RUN_REFERENCES_CONFIG_KEY, get_report_advice_rules, get_run_energy_references,
    validate_report_advice_rules, validate_run_energy_references,
)
from app.services.dingtalk import (
    DEFAULT_DINGTALK_ROBOT_WEBHOOK_PREFIX,
    DingTalkService,
    normalize_robot_webhook_prefix,
    normalize_robot_webhook_url,
    redact_dingtalk_request_error,
    resolve_robot_webhook_prefix,
    resolve_robot_webhook_url,
)
from app.services.system_runtime_notifications import (
    DEFAULT_SYSTEM_RUNTIME_NOTIFICATION_PREFIX,
    build_system_runtime_summary,
    resolve_system_runtime_webhook_prefix,
    resolve_system_runtime_webhook_url,
    send_system_runtime_notification,
)
from app.services.channel_binding_suggestions import (
    ChannelBindingSuggestionService,
    DEFAULT_SUGGESTION_DAYS,
)
from app.services.video_sources import VideoSourceConfigError, VideoSourceManager
from app.utils.jwt_utils import role_required, api_ok, api_error
from app.utils.pagination import paginate, paginated_response

bp = Blueprint("admin", __name__)
logger = logging.getLogger(__name__)
ALLOWED_VL_TEST_IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
ALLOWED_YOLO_MODEL_EXTENSIONS = {".pt"}
DEFAULT_MAX_YOLO_MODEL_SIZE = 500 * 1024 * 1024
DINGTALK_NOTIFICATION_MODES = {"app", "webhook"}
WEEKLY_REPORT_WEEKDAYS = {
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
}


def _normalize_config_bool(value, field_label: str) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in {0, 1}:
        return bool(value)
    raise ValueError(f"{field_label} 必须是布尔值")


def _normalize_weekly_report_day(value) -> str:
    normalized = str(value or "").strip().lower()
    if normalized not in WEEKLY_REPORT_WEEKDAYS:
        raise ValueError("weekly_report_day_of_week 不是有效的星期")
    return normalized


def _normalize_schedule_time(value, field_label: str) -> str:
    normalized = str(value or "").strip()
    try:
        parsed = datetime.strptime(normalized, "%H:%M")
    except ValueError as exc:
        raise ValueError(f"{field_label} 必须是 HH:MM 格式") from exc
    return parsed.strftime("%H:%M")


def _resolve_local_recognition_model_version(cfg: dict) -> str:
    parts = ["qwen3_vl_embedding"]
    if str(cfg.get("LOCAL_QWEN3_VL_RERANKER_MODEL_PATH", "") or "").strip():
        parts.append("reranker")
    return "+".join(parts)


def _safe_remote_model_status(cfg: dict) -> tuple[dict | None, str | None]:
    try:
        data = make_retrieval_control_client(cfg).get_json("/health/models")
        return data, None
    except InferenceServiceError as e:
        logger.warning("Failed to load remote retrieval model status: %s", e)
        return None, str(e)


def _safe_yolo_model_status(cfg: dict) -> tuple[dict | None, str | None]:
    try:
        data = make_detector_client(cfg, timeout=5).get_json("/v1/models/yolo/status")
        return data, None
    except InferenceServiceError as e:
        logger.warning("Failed to load YOLO model status: %s", e)
        return None, str(e)


def _max_yolo_model_size(config: dict) -> int:
    raw = config.get("MAX_YOLO_MODEL_SIZE")
    if raw is None or raw == "":
        return DEFAULT_MAX_YOLO_MODEL_SIZE
    try:
        return max(int(raw), 1)
    except (TypeError, ValueError):
        return DEFAULT_MAX_YOLO_MODEL_SIZE


def _parse_candidate_dish_ids(value) -> list[int]:
    if value is None or value == "":
        return []
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return []
        if stripped.startswith("["):
            value = json.loads(stripped)
        else:
            value = [part.strip() for part in stripped.split(",") if part.strip()]
    if not isinstance(value, (list, tuple, set)):
        raise ValueError("candidate_dish_ids 必须是数组")

    result: list[int] = []
    for item in value:
        result.append(int(item))
    return result


def _build_local_embedding_test_candidates(candidate_dish_ids: list[int]) -> tuple[list[dict], str]:
    if candidate_dish_ids:
        dishes = Dish.query.filter(
            Dish.id.in_(candidate_dish_ids),
            Dish.is_active.is_(True),
        ).all()
        dish_by_id = {dish.id: dish for dish in dishes}
        ordered = [dish_by_id[dish_id] for dish_id in candidate_dish_ids if dish_id in dish_by_id]
        return [
            {"id": dish.id, "name": dish.name, "description": dish.description or ""}
            for dish in ordered
        ], "selected"

    dishes = Dish.query.filter_by(is_active=True).order_by(Dish.name.asc()).all()
    return [
        {"id": dish.id, "name": dish.name, "description": dish.description or ""}
        for dish in dishes
    ], "all_active"


def _build_local_embedding_sample_stats(pipeline: str = "qwen") -> dict[str, int | str]:
    active_pipeline = "visual" if str(pipeline or "qwen").strip().lower() == "visual" else "qwen"
    status_column = (
        DishSampleImage.visual_embedding_status
        if active_pipeline == "visual"
        else DishSampleImage.embedding_status
    )
    base_query = DishSampleImage.query.join(Dish).filter(
        Dish.is_active.is_(True),
        DishSampleImage.is_active.is_(True),
    )
    return {
        "local_embedding_sample_pipeline": active_pipeline,
        "local_embedding_sample_image_count": base_query.count(),
        "local_embedding_sample_ready_count": base_query.filter(
            status_column == EmbeddingStatusEnum.ready,
        ).count(),
        "local_embedding_sample_pending_count": base_query.filter(
            status_column.in_([
                EmbeddingStatusEnum.pending,
                EmbeddingStatusEnum.processing,
            ]),
        ).count(),
        "local_embedding_sample_failed_count": base_query.filter(
            status_column == EmbeddingStatusEnum.failed,
        ).count(),
    }


def _build_latest_report_summary(report: Report | None) -> dict | None:
    if report is None:
        return None

    content = report.content or {}
    alerts = content.get("alerts") or []
    return {
        "report_id": report.id,
        "overall_score": content.get("overall_score"),
        "alert_count": len(alerts),
        "period_start": report.period_start.isoformat() if report.period_start else None,
        "period_end": report.period_end.isoformat() if report.period_end else None,
        "summary": report.summary,
        "created_at": report.created_at.isoformat() if report.created_at else None,
    }


def _load_latest_personal_reports(students: list[Student]) -> dict[str, Report]:
    target_ids = [str(student.id) for student in students]
    if not target_ids:
        return {}

    reports = Report.query.filter(
        Report.report_type == ReportTypeEnum.personal_weekly,
        Report.target_id.in_(target_ids),
    ).order_by(Report.target_id.asc(), Report.period_start.desc(), Report.created_at.desc()).all()

    latest_by_target: dict[str, Report] = {}
    for report in reports:
        if report.target_id not in latest_by_target:
            latest_by_target[report.target_id] = report
    return latest_by_target


def _video_source_manager() -> VideoSourceManager:
    return VideoSourceManager(current_app.config)


def _normalize_video_sync_meal_windows(value) -> list[dict[str, str]]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError as exc:
            raise ValueError("video_sync_meal_windows 必须是 JSON 数组") from exc
    if not isinstance(value, list) or not value:
        raise ValueError("video_sync_meal_windows 不能为空")

    result: list[dict[str, str]] = []
    for item in value:
        if not isinstance(item, dict):
            raise ValueError("video_sync_meal_windows 项格式无效")
        start = str(item.get("start") or "").strip()
        end = str(item.get("end") or "").strip()
        if not start or not end:
            raise ValueError("video_sync_meal_windows.start 和 end 不能为空")
        result.append({"start": start, "end": end})
    return result


def _parse_hhmm(value: str) -> tuple[int, int]:
    try:
        hour_str, minute_str = value.split(":", 1)
        hour = int(hour_str)
        minute = int(minute_str)
    except (AttributeError, ValueError) as exc:
        raise ValueError(f"时间格式必须是 HH:MM: {value}") from exc
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"时间超出范围: {value}")
    return hour, minute


def _normalize_meal_slots(value) -> list[dict[str, str]]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError as exc:
            raise ValueError("meal_slots 必须是 JSON 数组") from exc
    if not isinstance(value, list) or not value:
        raise ValueError("meal_slots 不能为空")

    result: list[dict[str, str]] = []
    seen_keys: set[str] = set()
    for item in value:
        if not isinstance(item, dict):
            raise ValueError("meal_slots 项格式无效")
        key = str(item.get("key") or "").strip()
        label = str(item.get("label") or "").strip()
        start = str(item.get("start") or "").strip()
        end = str(item.get("end") or "").strip()
        if not key:
            raise ValueError("meal_slots 每项必须包含 key")
        if not key.replace("_", "").isalnum():
            raise ValueError(f"meal_slots key 只能包含字母、数字、下划线: {key}")
        if not label:
            raise ValueError(f"meal_slots[{key}] 必须包含 label")
        if not start or not end:
            raise ValueError(f"meal_slots[{key}] 必须包含 start 和 end")
        hour, minute = _parse_hhmm(start)
        start = f"{hour:02d}:{minute:02d}"
        hour, minute = _parse_hhmm(end)
        end = f"{hour:02d}:{minute:02d}"
        if key in seen_keys:
            raise ValueError(f"meal_slots key 重复: {key}")
        seen_keys.add(key)
        result.append({"key": key, "label": label, "start": start, "end": end})
    return result


def _meal_slots_from_legacy(
    video_sync_windows: list[dict[str, str]] | None,
    reminder_meal_times: dict[str, str] | None,
) -> list[dict[str, str]]:
    """Convert legacy config values to unified meal_slots."""
    from app.services.runtime_config import build_meal_slots_from_legacy

    return build_meal_slots_from_legacy(video_sync_windows, reminder_meal_times)


def _normalize_menu_reminder_user_ids(value) -> list[int]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError as exc:
            raise ValueError("menu_reminder_responsible_user_ids 必须是用户 ID 数组") from exc
    if value in (None, ""):
        return []
    if not isinstance(value, list):
        raise ValueError("menu_reminder_responsible_user_ids 必须是用户 ID 数组")

    result: list[int] = []
    seen: set[int] = set()
    for item in value:
        try:
            user_id = int(item)
        except (TypeError, ValueError) as exc:
            raise ValueError("menu_reminder_responsible_user_ids 只能包含用户 ID") from exc
        if user_id in seen:
            continue
        seen.add(user_id)
        result.append(user_id)
    return result


def _normalize_menu_reminder_dingtalk_mode(value) -> str:
    normalized = str(value or "").strip().lower()
    if normalized not in DINGTALK_NOTIFICATION_MODES:
        raise ValueError("menu_reminder_dingtalk_mode 无效，可选：app, webhook")
    return normalized


def _configured_menu_reminder_dingtalk_mode(value) -> str:
    normalized = str(value or "app").strip().lower()
    return normalized if normalized in DINGTALK_NOTIFICATION_MODES else "app"


def _normalize_menu_reminder_meal_times(value) -> dict[str, str]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError as exc:
            raise ValueError("menu_reminder_meal_times 必须是 JSON 对象") from exc
    if not isinstance(value, dict):
        raise ValueError("menu_reminder_meal_times 必须是对象")

    result: dict[str, str] = {}
    for key in get_meal_slot_keys():
        time_text = str(value.get(key) or "").strip()
        if not time_text:
            raise ValueError("menu_reminder_meal_times 需要包含所有餐次时间")
        try:
            hour_str, minute_str = time_text.split(":", 1)
            hour = int(hour_str)
            minute = int(minute_str)
        except (AttributeError, ValueError) as exc:
            raise ValueError(f"{key} 提醒时间格式必须是 HH:MM") from exc
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            raise ValueError(f"{key} 提醒时间超出范围")
        result[key] = f"{hour:02d}:{minute:02d}"
    return result


def _normalize_recognition_menu_scope(value) -> str:
    normalized = str(value or "").strip().lower()
    if normalized not in RECOGNITION_MENU_SCOPES:
        allowed = ", ".join(RECOGNITION_MENU_SCOPES)
        raise ValueError(f"recognition_menu_scope 无效，可选：{allowed}")
    return normalized


def _normalize_fixed_candidate_meal_slots(value, config: dict) -> list[str]:
    if not isinstance(value, list):
        raise ValueError("fixed_candidate_meal_slots 必须是数组")
    allowed = set(get_meal_slot_keys(config))
    normalized = normalize_fixed_candidate_meal_slots(value, config)
    requested = {str(item or "").strip() for item in value}
    invalid = sorted(requested - allowed)
    if invalid:
        raise ValueError(f"fixed_candidate_meal_slots 包含无效餐次: {', '.join(invalid)}")
    return normalized


def _serialize_menu_reminder_responsible_users(user_ids: list[int]) -> list[dict]:
    if not user_ids:
        return []
    users = User.query.filter(User.id.in_(user_ids)).all()
    users_by_id = {user.id: user for user in users}
    return [
        users_by_id[user_id].to_dict()
        for user_id in user_ids
        if user_id in users_by_id
    ]


def _get_video_source_or_404(video_source_id: int) -> VideoSource:
    return VideoSource.query.get_or_404(video_source_id)


@bp.route("/users", methods=["GET"])
@role_required("admin")
def list_users():
    if _cleanup_duplicate_login_placeholders():
        db.session.commit()

    q = User.query.order_by(User.name, User.id)
    if search := request.args.get("search", "").strip():
        q = q.filter(or_(User.name.contains(search, autoescape=True), User.username.contains(search, autoescape=True)))
    if role := request.args.get("role"):
        q = q.filter(User.role == role)
    if dept_id := request.args.get("dept_id"):
        dept_ids = [dept_id]
        if request.args.get("include_descendants") != "false":
            dept_ids = _collect_department_descendant_ids(dept_id)
        q = q.filter(User.dept_id.in_(dept_ids))
    if request.args.get("active_only") != "false":
        q = q.filter(User.is_active)
    if request.args.get("status") == "inactive":
        q = q.filter(User.is_active.is_(False))
    items, total, page, page_size = paginate(q)
    return api_ok(paginated_response([u.to_dict() for u in items], total, page, page_size))


@bp.route("/departments", methods=["GET"])
@role_required("admin")
def list_departments():
    q = Department.query.order_by(
        Department.parent_dingtalk_dept_id.isnot(None),
        Department.parent_dingtalk_dept_id,
        Department.sort_order,
        Department.name,
    )
    if request.args.get("active_only") != "false":
        q = q.filter(Department.is_active)

    user_counts = dict(
        db.session.query(User.dept_id, db.func.count(User.id))
        .filter(User.is_active.is_(True), User.dept_id.isnot(None))
        .group_by(User.dept_id)
        .all()
    )
    return api_ok([
        {
            **department.to_dict(),
            "user_count": int(user_counts.get(department.dingtalk_dept_id, 0)),
        }
        for department in q.all()
    ])


def _collect_department_descendant_ids(dept_id: str) -> list[str]:
    departments = Department.query.filter(Department.is_active.is_(True)).all()
    children_by_parent: dict[str | None, list[str]] = {}
    for department in departments:
        children_by_parent.setdefault(department.parent_dingtalk_dept_id, []).append(department.dingtalk_dept_id)

    result: list[str] = []
    queue = [dept_id]
    seen = set()
    while queue:
        current = queue.pop(0)
        if current in seen:
            continue
        seen.add(current)
        result.append(current)
        queue.extend(children_by_parent.get(current, []))
    return result


@bp.route("/users", methods=["POST"])
@role_required("admin")
def create_user():
    try:
        values, password = validate_user_changes(request.get_json())
    except ValueError as exc:
        return api_error(str(exc))
    user = User(**values)
    user.set_password(password)
    db.session.add(user)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return api_error("登录名已存在", 409)
    return api_ok(user.to_dict()), 201


@bp.route("/users/<int:user_id>", methods=["PUT"])
@role_required("admin")
def update_user(user_id):
    user = User.query.get_or_404(user_id)
    data = request.get_json()
    try:
        values, password = validate_user_changes(data, user)
    except ValueError as exc:
        return api_error(str(exc))
    if user.id == request.current_user.id and (values.get("is_active") is False or values.get("role", user.role) != RoleEnum.admin):
        return api_error("不能停用当前登录用户或取消自己的管理员角色")
    for field, value in values.items():
        setattr(user, field, value)
    if password is not None:
        user.set_password(password)
    user = _merge_duplicate_login_placeholder(user, data)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return api_error("登录名已存在", 409)
    return api_ok(user.to_dict())


@bp.route("/users/<int:user_id>", methods=["DELETE"])
@role_required("admin")
def delete_user(user_id):
    user = User.query.get_or_404(user_id)
    if request.current_user.id == user.id:
        return api_error("不能删除当前登录用户")

    user.is_active = False
    db.session.commit()
    return api_ok(user.to_dict())


def _merge_duplicate_login_placeholder(user: User, data: dict) -> User:
    if not user.name:
        return user

    same_name_users = User.query.filter(
        User.id != user.id,
        User.name == user.name,
        User.is_active.is_(True),
    ).all()
    placeholders = [candidate for candidate in same_name_users if _is_login_placeholder(candidate)]

    if _is_login_placeholder(user):
        synced_users = [candidate for candidate in same_name_users if _is_synced_dingtalk_user(candidate)]
        if len(synced_users) != 1:
            return user
        canonical = synced_users[0]
        _copy_admin_managed_user_fields(user, canonical, data)
        placeholders.append(user)
    elif _is_synced_dingtalk_user(user):
        canonical = user
    else:
        return user

    for placeholder in placeholders:
        if placeholder.id != canonical.id:
            placeholder.is_active = False

    return canonical


def _is_login_placeholder(user: User) -> bool:
    return (
        user.is_active
        and user.username is None
        and not user.dept_id
        and not user.dept_name
        and user.sync_at is None
    )


def _is_synced_dingtalk_user(user: User) -> bool:
    return bool(user.sync_at or user.dept_id or user.dept_name)


def _copy_admin_managed_user_fields(source: User, target: User, data: dict):
    for field in ["role", "managed_class_ids", "managed_grade_ids", "student_ids"]:
        if field in data:
            setattr(target, field, getattr(source, field))


def _cleanup_duplicate_login_placeholders() -> bool:
    changed = False
    placeholders = User.query.filter(
        User.is_active.is_(True),
        User.username.is_(None),
        User.dept_id.is_(None),
        User.dept_name.is_(None),
        User.sync_at.is_(None),
    ).all()

    for placeholder in placeholders:
        if not placeholder.name:
            continue
        synced_users = User.query.filter(
            User.id != placeholder.id,
            User.name == placeholder.name,
            User.is_active.is_(True),
        ).all()
        synced_users = [candidate for candidate in synced_users if _is_synced_dingtalk_user(candidate)]
        if len(synced_users) != 1:
            continue

        canonical = synced_users[0]
        if _is_newer_update(placeholder.updated_at, canonical.updated_at):
            _copy_admin_managed_user_fields(placeholder, canonical, {
                "role": True,
                "managed_class_ids": True,
                "managed_grade_ids": True,
                "student_ids": True,
            })
        placeholder.is_active = False
        changed = True

    return changed


def _is_newer_update(source_updated_at, target_updated_at) -> bool:
    if not source_updated_at:
        return False
    if not target_updated_at:
        return True
    return source_updated_at.replace(tzinfo=None) > target_updated_at.replace(tzinfo=None)


@bp.route("/students", methods=["GET"])
@role_required("admin", "teacher", "grade_leader")
def list_students():
    # 学生查询已迁移至 app.modules.students；此处保留旧 URL 做兼容委托。
    from app.modules.students.services import student_service
    user = request.current_user
    args = request.args.to_dict()
    include_latest_report = str(args.pop("include_latest_report", "")).lower() in {"1", "true", "yes"}
    items, total, page, page_size = student_service.list_students(user, args, include_latest_report)
    return api_ok(paginated_response(items, total, page, page_size))


@bp.route("/students/<int:student_id>", methods=["PUT"])
@role_required("admin")
def update_student(student_id):
    # 学生编辑已迁移至 app.modules.students（仅本地字段）。
    from app.modules.students.services import student_service
    data = request.get_json() or {}
    try:
        student = student_service.update_student(student_id, data)
    except student_service.StudentManagementError as exc:
        return api_error(str(exc), exc.status_code)
    if not student:
        return api_error("学生不存在", 404)
    return api_ok(student.to_dict())


@bp.route("/config", methods=["GET"])
@role_required("admin")
def get_config():
    cfg = get_effective_config(current_app.config)
    meal_slots = get_meal_slots(cfg)
    derived_video_sync_windows = [{"start": slot["start"], "end": slot["end"]} for slot in meal_slots]
    derived_reminder_times = {slot["key"]: slot["start"] for slot in meal_slots}
    embedding_spec = get_local_model_spec(cfg, EMBEDDING_MODEL_TYPE)
    reranker_spec = get_local_model_spec(cfg, RERANKER_MODEL_TYPE)
    siglip_spec = get_local_model_spec(cfg, SIGLIP2_MODEL_TYPE)
    dino_spec = get_local_model_spec(cfg, DINOV3_MODEL_TYPE)
    remote_model_status, remote_model_error = _safe_remote_model_status(cfg)
    yolo_model_status, yolo_model_error = _safe_yolo_model_status(cfg)
    active_retrieval_pipeline = str(
        (remote_model_status or {}).get("retrieval_pipeline")
        or cfg.get("LOCAL_RETRIEVAL_PIPELINE", "qwen")
        or "qwen"
    ).strip().lower()
    if active_retrieval_pipeline not in {"qwen", "visual"}:
        active_retrieval_pipeline = "qwen"
    sample_stats = _build_local_embedding_sample_stats(active_retrieval_pipeline)
    active_video_source_summary = _video_source_manager().get_active_source_summary()
    menu_reminder_user_ids = _normalize_menu_reminder_user_ids(cfg.get("MENU_REMINDER_RESPONSIBLE_USER_IDS", []))
    try:
        menu_reminder_webhook_configured = bool(resolve_robot_webhook_url(cfg))
    except ValueError:
        menu_reminder_webhook_configured = False
    try:
        menu_reminder_webhook_prefix = resolve_robot_webhook_prefix(cfg)
    except ValueError:
        menu_reminder_webhook_prefix = DEFAULT_DINGTALK_ROBOT_WEBHOOK_PREFIX
    try:
        system_runtime_webhook_configured = bool(resolve_system_runtime_webhook_url(cfg))
    except ValueError:
        system_runtime_webhook_configured = False
    try:
        system_runtime_webhook_prefix = resolve_system_runtime_webhook_prefix(cfg)
    except ValueError:
        system_runtime_webhook_prefix = DEFAULT_SYSTEM_RUNTIME_NOTIFICATION_PREFIX
    # Only expose safe, non-secret config
    yolo_path = cfg.get("YOLO_MODEL_PATH", "")
    if yolo_model_status and yolo_model_status.get("yolo_model_path"):
        yolo_path = yolo_model_status["yolo_model_path"]
    return api_ok({
        "active_video_source_summary": active_video_source_summary,
        "roi_region": cfg.get("ROI_REGION"),
        "video_timezone": cfg.get("VIDEO_TIMEZONE", cfg.get("APP_TIMEZONE", "Asia/Shanghai")),
        "meal_slots": meal_slots,
        "report_nutrient_gains": get_report_nutrient_gains(cfg),
        "report_assessment_ranges": get_report_assessment_ranges(cfg),
        SCORING_SNAPSHOT_KEY: get_report_assessment_scoring(cfg),
        SENIOR_WEIGHTS_KEY: get_senior_weights(cfg),
        "report_advice_rules": get_report_advice_rules(cfg),
        "report_run_energy_references": get_run_energy_references(cfg),
        # Deprecated derived fields kept for backward compatibility.
        "video_sync_meal_windows": cfg.get("VIDEO_SYNC_MEAL_WINDOWS") or derived_video_sync_windows,
        "video_analysis_max_concurrency": cfg.get("VIDEO_ANALYSIS_MAX_CONCURRENCY", 2),
        "video_extract_decode_backend": cfg.get("VIDEO_EXTRACT_DECODE_BACKEND", "opencv"),
        "video_extract_gpu_max_concurrency": cfg.get("VIDEO_EXTRACT_GPU_MAX_CONCURRENCY", 2),
        "event_scan_fps": cfg.get("EVENT_SCAN_FPS", 12.0),
        "legacy_analysis_max_width": cfg.get("LEGACY_ANALYSIS_MAX_WIDTH", 960),
        "legacy_analysis_max_height": cfg.get("LEGACY_ANALYSIS_MAX_HEIGHT", 540),
        "legacy_quick_stable_frames_min": cfg.get("LEGACY_QUICK_STABLE_FRAMES_MIN", 1),
        "legacy_min_event_gap_seconds": cfg.get("LEGACY_MIN_EVENT_GAP_SECONDS", 0.8),
        "fg_ratio_threshold": cfg.get("FG_RATIO_THRESHOLD", 0.10),
        "menu_reminder_enabled": cfg.get("MENU_REMINDER_ENABLED", True),
        "menu_reminder_before_minutes": cfg.get("MENU_REMINDER_BEFORE_MINUTES", 30),
        "menu_reminder_meal_times": cfg.get("MENU_REMINDER_MEAL_TIMES") or derived_reminder_times,
        "menu_reminder_responsible_user_ids": menu_reminder_user_ids,
        "menu_reminder_responsible_users": _serialize_menu_reminder_responsible_users(menu_reminder_user_ids),
        "menu_reminder_dingtalk_mode": _configured_menu_reminder_dingtalk_mode(
            cfg.get("MENU_REMINDER_DINGTALK_MODE")
        ),
        "menu_reminder_dingtalk_webhook_configured": menu_reminder_webhook_configured,
        "menu_reminder_dingtalk_webhook_prefix": menu_reminder_webhook_prefix,
        "system_runtime_notification_enabled": cfg.get(
            "SYSTEM_RUNTIME_NOTIFICATION_ENABLED", False
        ),
        "system_runtime_notification_webhook_configured": system_runtime_webhook_configured,
        "system_runtime_notification_webhook_prefix": system_runtime_webhook_prefix,
        "system_runtime_notification_time": cfg.get(
            "SYSTEM_RUNTIME_NOTIFICATION_TIME", "08:10"
        ),
        "nutrition_alert_notification_enabled": cfg.get(
            "NUTRITION_ALERT_NOTIFICATION_ENABLED", True
        ),
        "weekly_report_day_of_week": cfg.get("WEEKLY_REPORT_DAY_OF_WEEK", "sunday"),
        "weekly_report_time": cfg.get("WEEKLY_REPORT_TIME", "08:00"),
        "time_offset_tolerance": cfg.get("TIME_OFFSET_TOLERANCE", 1),
        "time_match_window_stages": list(normalize_match_window_stages(cfg.get("TIME_MATCH_WINDOW_STAGES"))),
        "price_tolerance": cfg.get("PRICE_TOLERANCE", 0.5),
        "time_offset_calibration": cfg.get("TIME_OFFSET_CALIBRATION", 0.0),
        "qwen_model": cfg.get("QWEN_MODEL", "qwen-vl-max"),
        "dish_recognition_mode": cfg.get("DISH_RECOGNITION_MODE", "local_embedding"),
        "retrieval_pipeline": active_retrieval_pipeline,
        "recognition_menu_scope": normalize_recognition_menu_scope(cfg.get("RECOGNITION_MENU_SCOPE", "all")),
        "fixed_candidate_meal_slots": normalize_fixed_candidate_meal_slots(
            cfg.get("FIXED_CANDIDATE_MEAL_SLOTS"),
            cfg,
        ),
        "yolo_model_path": yolo_path,
        "yolo_model_ready": bool(yolo_model_status.get("yolo_model_ready")) if yolo_model_status else False,
        "yolo_model_filename": str(yolo_model_status.get("yolo_model_filename") or "") if yolo_model_status else "",
        "yolo_model_status_error": yolo_model_error,
        "retrieval_api_base_url": cfg.get("RETRIEVAL_API_BASE_URL", ""),
        "retrieval_api_status_error": remote_model_error,
        "local_recognition_model_version": _resolve_local_recognition_model_version(cfg),
        "hf_endpoint": (remote_model_status or {}).get("hf_endpoint", cfg.get("HF_ENDPOINT", "https://hf-mirror.com")),
        "local_model_storage_path": (remote_model_status or {}).get("local_model_storage_path", cfg.get("LOCAL_MODEL_STORAGE_PATH", "/data/models")),
        "local_runtime_config_path": (remote_model_status or {}).get("local_runtime_config_path", cfg.get("LOCAL_RUNTIME_CONFIG_PATH", "")),
        "local_model_variants": list(MODEL_VARIANTS),
        "local_qwen3_vl_embedding_active_variant": (remote_model_status or {}).get("embedding_active_variant", embedding_spec["active_variant"]),
        "local_qwen3_vl_embedding_repo_id": (remote_model_status or {}).get("embedding_repo_id", embedding_spec["repo_id"]),
        "local_qwen3_vl_embedding_model_path": (remote_model_status or {}).get("embedding_model_path", cfg.get("LOCAL_QWEN3_VL_EMBEDDING_MODEL_PATH", "")),
        "local_qwen3_vl_embedding_model_downloaded": (remote_model_status or {}).get("embedding_model_downloaded", is_local_model_ready(embedding_spec["path"])),
        "local_qwen3_vl_reranker_active_variant": (remote_model_status or {}).get("reranker_active_variant", reranker_spec["active_variant"]),
        "local_qwen3_vl_reranker_repo_id": (remote_model_status or {}).get("reranker_repo_id", reranker_spec["repo_id"]),
        "local_qwen3_vl_reranker_model_path": (remote_model_status or {}).get("reranker_model_path", cfg.get("LOCAL_QWEN3_VL_RERANKER_MODEL_PATH", "")),
        "local_qwen3_vl_reranker_model_downloaded": (remote_model_status or {}).get("reranker_model_downloaded", is_local_model_ready(reranker_spec["path"])),
        "local_rerank_enabled": (remote_model_status or {}).get("reranker_enabled", cfg.get("LOCAL_RERANK_ENABLED", True)),
        "local_siglip2_repo_id": (remote_model_status or {}).get("siglip2_repo_id", siglip_spec["repo_id"]),
        "local_siglip2_model_path": (remote_model_status or {}).get("siglip2_model_path", siglip_spec["path"]),
        "local_siglip2_model_downloaded": (remote_model_status or {}).get("siglip2_model_downloaded", is_managed_model_ready(siglip_spec["path"])),
        "local_dinov3_repo_id": (remote_model_status or {}).get("dinov3_repo_id", dino_spec["repo_id"]),
        "local_dinov3_model_path": (remote_model_status or {}).get("dinov3_model_path", dino_spec["path"]),
        "local_dinov3_model_downloaded": (remote_model_status or {}).get("dinov3_model_downloaded", is_managed_model_ready(dino_spec["path"])),
        "local_qwen3_vl_reranker_instruction": cfg.get("LOCAL_QWEN3_VL_RERANKER_INSTRUCTION", ""),
        "local_embedding_index_dir": (remote_model_status or {}).get("index_dir", cfg.get("LOCAL_EMBEDDING_INDEX_DIR", "/data/images/embedding_index")),
        "local_embedding_index_ready": (remote_model_status or {}).get("index_ready"),
        "visual_embedding_index_dir": (remote_model_status or {}).get("visual_index_dir"),
        "visual_embedding_index_ready": (remote_model_status or {}).get("visual_index_ready", False),
        **sample_stats,
        "local_embedding_similarity_threshold": cfg.get("LOCAL_EMBEDDING_SIMILARITY_THRESHOLD", 0.35),
        "local_embedding_topk": cfg.get("LOCAL_EMBEDDING_TOPK", 5),
        "sample_image_min_edge": cfg.get("SAMPLE_IMAGE_MIN_EDGE", 128),
        "sample_image_max_pixels": cfg.get("SAMPLE_IMAGE_MAX_PIXELS", 16_777_216),
        "sample_image_max_aspect_ratio": cfg.get("SAMPLE_IMAGE_MAX_ASPECT_RATIO", 3.0),
        "local_rerank_topn": cfg.get("LOCAL_RERANK_TOPN", 3),
        "local_rerank_score_threshold": cfg.get("LOCAL_RERANK_SCORE_THRESHOLD", 0.5),
        "local_rebuild_sample_embeddings_on_upload": cfg.get("LOCAL_REBUILD_SAMPLE_EMBEDDINGS_ON_UPLOAD", True),
        "qwen_max_qps": cfg.get("QWEN_MAX_QPS", 10),
        "qwen_temperature": cfg.get("QWEN_TEMPERATURE", 0.1),
        "qwen_recognition_system_prompt": cfg.get("QWEN_RECOGNITION_SYSTEM_PROMPT", ""),
        "qwen_recognition_user_prompt_template": cfg.get("QWEN_RECOGNITION_USER_PROMPT_TEMPLATE", ""),
        "qwen_description_system_prompt": cfg.get("QWEN_DESCRIPTION_SYSTEM_PROMPT", ""),
        "qwen_description_user_prompt": cfg.get("QWEN_DESCRIPTION_USER_PROMPT", ""),
        "nutrition_system_prompt": cfg.get("NUTRITION_SYSTEM_PROMPT", ""),
        "nutrition_prompt_template": cfg.get("NUTRITION_PROMPT_TEMPLATE", ""),
    })


@bp.route("/report-advice/import-preview", methods=["POST"])
@role_required("admin")
def preview_report_advice_import():
    from app.services.report_advice_import import preview_advice_import
    upload = request.files.get("file")
    if upload is None or not (upload.filename or "").lower().endswith(".xlsx"):
        return api_error("请上传 .xlsx 文件", 400)
    try:
        return api_ok(preview_advice_import(upload.stream, get_effective_config(current_app.config)))
    except ValueError as exc:
        return api_error(str(exc), 400)


@bp.route("/report-advice/import-template", methods=["GET"])
@role_required("admin")
def download_report_advice_template():
    from app.services.report_advice_import import advice_import_template
    return send_file(advice_import_template(get_effective_config(current_app.config)), as_attachment=True,
                     download_name="weekly-report-advice.xlsx", mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@bp.route("/config", methods=["PUT"])
@role_required("admin")
def update_config():
    data = request.get_json() or {}
    updates = {}
    effective_config = get_effective_config(current_app.config)
    try:
        if "report_assessment_ranges" in data:
            updates["REPORT_ASSESSMENT_RANGES"] = validate_report_assessment_ranges(
                data["report_assessment_ranges"], get_report_assessment_ranges(effective_config),
            )
        if SCORING_SNAPSHOT_KEY in data:
            updates[SCORING_CONFIG_KEY] = validate_report_assessment_scoring(data[SCORING_SNAPSHOT_KEY])
        if SENIOR_WEIGHTS_KEY in data:
            updates[SENIOR_WEIGHTS_CONFIG_KEY] = validate_senior_weights(data[SENIOR_WEIGHTS_KEY])
        if "report_advice_rules" in data:
            updates[RULES_CONFIG_KEY] = validate_report_advice_rules(
                data["report_advice_rules"], effective_config.get(RULES_CONFIG_KEY),
            )
        if "report_run_energy_references" in data:
            updates[RUN_REFERENCES_CONFIG_KEY] = validate_run_energy_references(data["report_run_energy_references"])
        if "report_nutrient_gains" in data:
            gains = get_report_nutrient_gains(effective_config)
            gains.update(validate_report_nutrient_gains(data["report_nutrient_gains"]))
            updates["REPORT_NUTRIENT_GAINS"] = gains
        if "time_match_window_stages" in data:
            updates["TIME_MATCH_WINDOW_STAGES"] = validate_match_window_stages(data["time_match_window_stages"])
        if "meal_slots" in data:
            updates["MEAL_SLOTS"] = _normalize_meal_slots(data.get("meal_slots"))
        elif "video_sync_meal_windows" in data or "menu_reminder_meal_times" in data:
            video_sync_windows = None
            reminder_meal_times = None
            if "video_sync_meal_windows" in data:
                video_sync_windows = _normalize_video_sync_meal_windows(data.get("video_sync_meal_windows"))
            if "menu_reminder_meal_times" in data:
                reminder_meal_times = _normalize_menu_reminder_meal_times(data.get("menu_reminder_meal_times"))
            updates["MEAL_SLOTS"] = _meal_slots_from_legacy(video_sync_windows, reminder_meal_times)
        if "video_analysis_max_concurrency" in data:
            concurrency = int(data.get("video_analysis_max_concurrency"))
            if concurrency < 1:
                raise ValueError("video_analysis_max_concurrency 必须大于等于 1")
            updates["VIDEO_ANALYSIS_MAX_CONCURRENCY"] = concurrency
        if "menu_reminder_responsible_user_ids" in data:
            updates["MENU_REMINDER_RESPONSIBLE_USER_IDS"] = _normalize_menu_reminder_user_ids(
                data.get("menu_reminder_responsible_user_ids"),
            )
        if "menu_reminder_dingtalk_mode" in data:
            updates["MENU_REMINDER_DINGTALK_MODE"] = _normalize_menu_reminder_dingtalk_mode(
                data.get("menu_reminder_dingtalk_mode")
            )
        if "menu_reminder_dingtalk_webhook" in data:
            updates["MENU_REMINDER_DINGTALK_WEBHOOK_URL"] = normalize_robot_webhook_url(
                data.get("menu_reminder_dingtalk_webhook")
            )
        if "menu_reminder_dingtalk_webhook_prefix" in data:
            updates["MENU_REMINDER_DINGTALK_WEBHOOK_PREFIX"] = normalize_robot_webhook_prefix(
                data.get("menu_reminder_dingtalk_webhook_prefix")
            )
        if "system_runtime_notification_enabled" in data:
            updates["SYSTEM_RUNTIME_NOTIFICATION_ENABLED"] = _normalize_config_bool(
                data.get("system_runtime_notification_enabled"),
                "system_runtime_notification_enabled",
            )
        if "system_runtime_notification_webhook" in data:
            updates["SYSTEM_RUNTIME_NOTIFICATION_WEBHOOK_URL"] = normalize_robot_webhook_url(
                data.get("system_runtime_notification_webhook")
            )
        if "system_runtime_notification_webhook_prefix" in data:
            updates["SYSTEM_RUNTIME_NOTIFICATION_WEBHOOK_PREFIX"] = normalize_robot_webhook_prefix(
                data.get("system_runtime_notification_webhook_prefix")
            )
        if "system_runtime_notification_time" in data:
            updates["SYSTEM_RUNTIME_NOTIFICATION_TIME"] = _normalize_schedule_time(
                data.get("system_runtime_notification_time"),
                "system_runtime_notification_time",
            )
        if "menu_reminder_enabled" in data:
            updates["MENU_REMINDER_ENABLED"] = bool(data.get("menu_reminder_enabled"))
        if "menu_reminder_before_minutes" in data:
            before_minutes = int(data.get("menu_reminder_before_minutes"))
            if before_minutes < 0 or before_minutes > 240:
                raise ValueError("menu_reminder_before_minutes 必须在 0 到 240 之间")
            updates["MENU_REMINDER_BEFORE_MINUTES"] = before_minutes
        if "nutrition_alert_notification_enabled" in data:
            updates["NUTRITION_ALERT_NOTIFICATION_ENABLED"] = _normalize_config_bool(
                data.get("nutrition_alert_notification_enabled"),
                "nutrition_alert_notification_enabled",
            )
        if "weekly_report_day_of_week" in data:
            updates["WEEKLY_REPORT_DAY_OF_WEEK"] = _normalize_weekly_report_day(
                data.get("weekly_report_day_of_week")
            )
        if "weekly_report_time" in data:
            updates["WEEKLY_REPORT_TIME"] = _normalize_schedule_time(
                data.get("weekly_report_time"), "weekly_report_time"
            )
        if "recognition_menu_scope" in data:
            updates["RECOGNITION_MENU_SCOPE"] = _normalize_recognition_menu_scope(
                data.get("recognition_menu_scope"),
            )
        if "fixed_candidate_meal_slots" in data:
            validation_config = dict(effective_config)
            validation_config.update(updates)
            updates["FIXED_CANDIDATE_MEAL_SLOTS"] = _normalize_fixed_candidate_meal_slots(
                data.get("fixed_candidate_meal_slots"),
                validation_config,
            )
        if "time_offset_calibration" in data:
            try:
                time_offset_value = float(data.get("time_offset_calibration"))
            except (TypeError, ValueError):
                raise ValueError("time_offset_calibration 必须是数字")
            if not abs(time_offset_value) <= 86400:
                raise ValueError("time_offset_calibration 绝对值不能超过 86400 秒")
            updates["TIME_OFFSET_CALIBRATION"] = time_offset_value

        proposed_config = dict(effective_config)
        proposed_config.update(updates)
        proposed_mode = _configured_menu_reminder_dingtalk_mode(
            proposed_config.get("MENU_REMINDER_DINGTALK_MODE")
        )
        if proposed_mode == "webhook" and not resolve_robot_webhook_url(proposed_config):
            raise ValueError("选择 Webhook 推送时必须配置钉钉机器人 Webhook")
        if (
            proposed_config.get("SYSTEM_RUNTIME_NOTIFICATION_ENABLED", False)
            and not resolve_system_runtime_webhook_url(proposed_config)
        ):
            raise ValueError("开启系统运行通知前必须配置独立的钉钉机器人 Webhook")
    except ValueError as e:
        return api_error(str(e))

    if not updates:
        return api_error("没有可更新的配置项")

    path = persist_runtime_overrides(current_app.config, updates)
    current_app.config.update(updates)
    current_app.config["LOCAL_RUNTIME_CONFIG_PATH"] = path
    return api_ok({
        "message": "系统配置已更新",
        "updated_keys": list(updates.keys()),
        "runtime_config_path": path,
    })


@bp.route("/config/menu-reminder-webhook/test", methods=["POST"])
@role_required("admin")
def test_menu_reminder_webhook():
    cfg = get_effective_config(current_app.config)
    try:
        if not resolve_robot_webhook_url(cfg):
            return api_error("请先保存钉钉机器人 Webhook 配置")

        prefix = resolve_robot_webhook_prefix(cfg)
        sent_at = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")
        result = DingTalkService(cfg).send_robot_webhook({
            "msgtype": "text",
            "text": {
                "content": (
                    f"{prefix} Webhook 测试推送成功。\n"
                    f"发送时间：{sent_at}\n"
                    "收到此消息表示群机器人配置可正常使用。"
                ),
            },
        })
    except ValueError as exc:
        return api_error(str(exc))
    except Exception as exc:
        safe_error = redact_dingtalk_request_error(exc)
        logger.warning("DingTalk webhook test push failed: %s", safe_error)
        return api_error(f"测试推送失败：{safe_error}", 502)

    if str(result.get("errcode")) != "0":
        error_message = redact_dingtalk_request_error(result.get("errmsg") or "钉钉返回未知错误")
        logger.warning(
            "DingTalk webhook test push rejected: errcode=%s, errmsg=%s",
            result.get("errcode"),
            error_message,
        )
        return api_error(f"测试推送失败：{error_message}", 502)

    return api_ok({
        "message": "测试消息已发送，请在钉钉群中确认",
        "sent_at": sent_at,
    })


@bp.route("/config/system-runtime-webhook/test", methods=["POST"])
@role_required("admin")
def test_system_runtime_webhook():
    cfg = get_effective_config(current_app.config)
    try:
        if not resolve_system_runtime_webhook_url(cfg):
            return api_error("请先保存系统运行通知 Webhook 配置")

        try:
            notification_timezone = ZoneInfo(str(cfg.get("APP_TIMEZONE") or "Asia/Shanghai"))
        except Exception:
            notification_timezone = ZoneInfo("Asia/Shanghai")
        now = datetime.now(notification_timezone)
        target_date = now.date() - timedelta(days=1)
        summary = build_system_runtime_summary(target_date, now=now)
        summary["test"] = True
        send_system_runtime_notification(cfg, summary)
    except ValueError as exc:
        return api_error(str(exc))
    except Exception as exc:
        safe_error = redact_dingtalk_request_error(exc)
        logger.warning("System runtime webhook test push failed: %s", safe_error)
        return api_error(f"测试推送失败：{safe_error}", 502)

    return api_ok({
        "message": "系统运行日报测试消息已发送，请在钉钉群中确认",
        "date": target_date.isoformat(),
        "health": summary["health"]["overall"],
    })


@bp.route("/config/yolo-model", methods=["POST"])
@role_required("admin")
def upload_yolo_model():
    if "model_file" not in request.files:
        return api_error("请上传模型文件")

    model_file = request.files["model_file"]
    if not model_file or not model_file.filename:
        return api_error("文件名无效")

    ext = os.path.splitext(model_file.filename)[1].lower()
    if ext not in ALLOWED_YOLO_MODEL_EXTENSIONS:
        return api_error(f"不支持的模型格式，请上传 {', '.join(sorted(ALLOWED_YOLO_MODEL_EXTENSIONS))} 格式")

    content_length = request.content_length
    max_size = _max_yolo_model_size(current_app.config)
    if content_length is not None and content_length > max_size:
        return api_error(f"模型文件大小超过限制 {max_size / (1024 * 1024):.0f} MB")

    tmp_path = ""
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=ext) as tmp:
            model_file.save(tmp.name)
            tmp_path = tmp.name

        actual_size = os.path.getsize(tmp_path)
        if actual_size > max_size:
            return api_error(f"模型文件大小超过限制 {max_size / (1024 * 1024):.0f} MB")

        client = make_detector_client(get_effective_config(current_app.config), timeout=300)
        result = client.post_form_files(
            "/v1/models/yolo/upload",
            file_paths={"model_file": tmp_path},
        )

        yolo_model_path = result.get("yolo_model_path")
        if yolo_model_path:
            runtime_path = persist_runtime_overrides(current_app.config, {"YOLO_MODEL_PATH": yolo_model_path})
            current_app.config["YOLO_MODEL_PATH"] = yolo_model_path
            current_app.config["LOCAL_RUNTIME_CONFIG_PATH"] = runtime_path

        return api_ok(result)
    except InferenceServiceError as e:
        return api_error(str(e), getattr(e, "status_code", 502))
    except OSError as e:
        logger.error("YOLO model upload failed: %s", e, exc_info=True)
        return api_error(f"模型文件处理失败: {str(e)}", 500)
    except Exception as e:
        logger.error("YOLO model upload failed: %s", e, exc_info=True)
        return api_error(f"上传 YOLO 模型失败: {str(e)}", 500)
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


@bp.route("/video-sources", methods=["GET"])
@role_required("admin")
def list_video_sources():
    return api_ok({"items": _video_source_manager().list_sources()})


@bp.route("/video-sources", methods=["POST"])
@role_required("admin")
def create_video_source():
    data = request.get_json() or {}
    try:
        payload = _video_source_manager().create_source(data)
    except VideoSourceConfigError as e:
        return api_error(str(e))
    return api_ok(payload)


@bp.route("/video-sources/hikvision/discover", methods=["POST"])
@role_required("admin")
def discover_hikvision_video_source():
    data = request.get_json() or {}
    source = None
    video_source_id = data.get("video_source_id")
    if video_source_id not in (None, ""):
        source = _get_video_source_or_404(int(video_source_id))
    try:
        payload = _video_source_manager().discover_hikvision_device(data, existing_source=source)
    except VideoSourceConfigError as e:
        return api_error(str(e))
    return api_ok(payload)


@bp.route("/video-sources/nvr/discover", methods=["POST"])
@role_required("admin")
def discover_nvr_video_source():
    data = request.get_json() or {}
    source = None
    video_source_id = data.get("video_source_id")
    if video_source_id not in (None, ""):
        source = _get_video_source_or_404(int(video_source_id))
    try:
        payload = _video_source_manager().discover_nvr_device(data, existing_source=source)
    except VideoSourceConfigError as e:
        return api_error(str(e))
    return api_ok(payload)


@bp.route("/video-sources/<int:video_source_id>", methods=["GET"])
@role_required("admin")
def get_video_source(video_source_id):
    source = _get_video_source_or_404(video_source_id)
    return api_ok(_video_source_manager().serialize_detail(source))


@bp.route("/video-sources/<int:video_source_id>", methods=["PUT"])
@role_required("admin")
def update_video_source(video_source_id):
    source = _get_video_source_or_404(video_source_id)
    data = request.get_json() or {}
    try:
        payload = _video_source_manager().update_source(source, data)
    except VideoSourceConfigError as e:
        return api_error(str(e))
    return api_ok(payload)


@bp.route("/video-sources/<int:video_source_id>/activate", methods=["POST"])
@role_required("admin")
def activate_video_source(video_source_id):
    source = _get_video_source_or_404(video_source_id)
    try:
        payload = _video_source_manager().activate_source(source)
    except VideoSourceConfigError as e:
        return api_error(str(e))
    return api_ok(payload)


@bp.route("/video-sources/<int:video_source_id>/validate", methods=["POST"])
@role_required("admin")
def validate_video_source(video_source_id):
    source = _get_video_source_or_404(video_source_id)
    try:
        payload = _video_source_manager().validate_source(source)
    except VideoSourceConfigError as e:
        return api_error(str(e))
    return api_ok(payload)


@bp.route("/video-sources/<int:video_source_id>/channels", methods=["GET"])
@role_required("admin")
def list_video_source_channels(video_source_id):
    source = _get_video_source_or_404(video_source_id)
    return api_ok(_video_source_manager().list_source_channels(source))


@bp.route("/video-sources/<int:video_source_id>/channels/<channel_id>/snapshot", methods=["POST"])
@role_required("admin")
def capture_video_source_channel_snapshot(video_source_id, channel_id):
    source = _get_video_source_or_404(video_source_id)
    try:
        result = _video_source_manager().capture_source_snapshot(source, channel_id)
    except VideoSourceConfigError as e:
        return api_error(str(e))
    except Exception as e:
        logger.error("Failed to capture video source snapshot: %s", e, exc_info=True)
        return api_error(f"抓拍失败: {str(e)}")
    return api_ok({
        "image_base64": base64.b64encode(result["content"]).decode("utf-8"),
        "content_type": result.get("content_type", "image/jpeg"),
        "captured_at": datetime.now().isoformat(),
        "channel_id": result.get("channel_id", str(channel_id or "")),
    })


@bp.route("/video-sources/<int:video_source_id>/channels/<channel_id>/plugin-preview-config", methods=["GET"])
@role_required("admin")
def get_video_source_channel_plugin_preview_config(video_source_id, channel_id):
    source = _get_video_source_or_404(video_source_id)
    try:
        payload = _video_source_manager().get_plugin_preview_config(source, channel_id)
    except VideoSourceConfigError as e:
        return api_error(str(e))
    return api_ok(payload)


@bp.route("/video-sources/<int:video_source_id>/channels/<channel_id>/roi", methods=["PUT"])
@role_required("admin")
def update_video_source_channel_roi(video_source_id, channel_id):
    source = _get_video_source_or_404(video_source_id)
    data = request.get_json() or {}
    try:
        payload = _video_source_manager().update_channel_roi(
            source,
            channel_id,
            data.get("roi_region"),
            image_width=data.get("image_width"),
            image_height=data.get("image_height"),
        )
    except VideoSourceConfigError as e:
        return api_error(str(e))
    return api_ok(payload)


@bp.route("/video-sources/<int:video_source_id>/channels/<channel_id>/location-alias", methods=["PUT"])
@role_required("admin")
def update_video_source_channel_location_alias(video_source_id, channel_id):
    source = _get_video_source_or_404(video_source_id)
    data = request.get_json() or {}
    try:
        payload = _video_source_manager().update_channel_location_alias(
            source,
            channel_id,
            data.get("location_alias"),
        )
    except VideoSourceConfigError as e:
        return api_error(str(e))
    return api_ok(payload)


@bp.route("/video-channel-binding-suggestions", methods=["GET"])
@role_required("admin")
def list_video_channel_binding_suggestions():
    raw_days = request.args.get("days", DEFAULT_SUGGESTION_DAYS)
    try:
        days = int(raw_days)
        payload = ChannelBindingSuggestionService(current_app.config).build_suggestions(days=days)
    except ValueError as e:
        return api_error(str(e))
    return api_ok(payload)


@bp.route("/video-sources/<int:video_source_id>", methods=["DELETE"])
@role_required("admin")
def delete_video_source(video_source_id):
    source = _get_video_source_or_404(video_source_id)
    try:
        _video_source_manager().delete_source(source)
    except VideoSourceConfigError as e:
        return api_error(str(e))
    return api_ok({"id": video_source_id})


@bp.route("/vl-test", methods=["POST"])
@role_required("admin")
def debug_vl_prompt():
    if "image" not in request.files:
        return api_error("请上传图片文件")

    image_file = request.files["image"]
    if not image_file.filename:
        return api_error("文件名无效")

    ext = os.path.splitext(image_file.filename)[1].lower()
    if ext not in ALLOWED_VL_TEST_IMAGE_EXTENSIONS:
        return api_error(f"不支持的图片格式，请上传 {', '.join(sorted(ALLOWED_VL_TEST_IMAGE_EXTENSIONS))} 格式")

    user_prompt = (request.form.get("user_prompt") or request.form.get("prompt") or "").strip()
    system_prompt = (request.form.get("system_prompt") or "").strip()
    temperature_raw = (request.form.get("temperature") or "").strip()
    if not user_prompt:
        return api_error("请输入提示词")

    temperature = None
    if temperature_raw:
        try:
            temperature = float(temperature_raw)
        except ValueError:
            return api_error("temperature 必须是数字")
        if temperature < 0 or temperature > 1:
            return api_error("temperature 必须在 0 到 1 之间")

    config = get_effective_config(current_app.config)
    if not config.get("QWEN_API_KEY"):
        return api_error("VL服务未配置 (QWEN_API_KEY)", 503)
    if not config.get("QWEN_API_URL"):
        return api_error("VL服务未配置 (QWEN_API_URL)", 503)

    tmp_path = ""
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=ext) as tmp:
            image_file.save(tmp.name)
            tmp_path = tmp.name

        from app.services.qwen_vl import QwenVLService

        result = QwenVLService(config).debug_image_prompt(
            image_path=tmp_path,
            user_prompt=user_prompt,
            system_prompt=system_prompt,
            temperature=temperature,
        )
        return api_ok({
            "filename": image_file.filename,
            "content_type": image_file.mimetype,
            "prompt": user_prompt,
            "system_prompt": system_prompt,
            "model": result.get("model", ""),
            "temperature": result.get("temperature"),
            "request_format": result.get("request_format", ""),
            "content": result.get("content", ""),
            "parsed_json": result.get("parsed_json"),
            "json_parse_error": result.get("json_parse_error", ""),
            "raw_response": result.get("raw_response"),
        })
    except ValueError as e:
        return api_error(str(e))
    except Exception as e:
        logger.error("VL debug request failed: %s", e, exc_info=True)
        return api_error(f"VL 调试失败: {str(e)}", 500)
    finally:
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


@bp.route("/local-embedding-test", methods=["POST"])
@role_required("admin")
def debug_local_embedding():
    if "image" not in request.files:
        return api_error("请上传图片文件")

    image_file = request.files["image"]
    if not image_file.filename:
        return api_error("文件名无效")

    ext = os.path.splitext(image_file.filename)[1].lower()
    if ext not in ALLOWED_VL_TEST_IMAGE_EXTENSIONS:
        return api_error(f"不支持的图片格式，请上传 {', '.join(sorted(ALLOWED_VL_TEST_IMAGE_EXTENSIONS))} 格式")

    try:
        candidate_dish_ids = _parse_candidate_dish_ids(
            request.form.get("candidate_dish_ids") or request.form.get("dish_ids"),
        )
    except (ValueError, json.JSONDecodeError):
        return api_error("candidate_dish_ids 格式无效")

    config = get_effective_config(current_app.config)
    if not is_local_recognition_mode(config.get("DISH_RECOGNITION_MODE", "vl")):
        return api_error("当前识别模式不是 local_embedding", 400)

    candidate_dishes, candidate_source = _build_local_embedding_test_candidates(candidate_dish_ids)
    if not candidate_dishes:
        return api_error("没有可用的候选菜品，请先添加启用中的菜品或传入 candidate_dish_ids", 400)

    tmp_path = ""
    started = time.perf_counter()
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=ext) as tmp:
            image_file.save(tmp.name)
            tmp_path = tmp.name

        from app.services.dish_recognition import DishRecognitionService

        result = DishRecognitionService(config).recognize_dishes(tmp_path, candidate_dishes)
        total_ms = int(round((time.perf_counter() - started) * 1000))
        return api_ok({
            "filename": image_file.filename,
            "content_type": image_file.mimetype,
            "candidate_source": candidate_source,
            "candidate_count": len(candidate_dishes),
            "candidate_dishes": candidate_dishes,
            "recognized_dishes": result.get("dishes", []),
            "regions": result.get("regions", []),
            "region_results": result.get("region_results", []),
            "detector_backend": result.get("detector_backend", "full_image"),
            "model_version": result.get("model_version", ""),
            "notes": result.get("notes", ""),
            "raw_response": result.get("raw_response"),
            "timings_ms": {
                "total": total_ms,
                "recognition": result.get("timings_ms", {}),
            },
        })
    except ValueError as e:
        return api_error(str(e))
    except InferenceServiceError as e:
        return api_error(str(e), getattr(e, "status_code", 502))
    except Exception as e:
        logger.error("Local embedding debug request failed: %s", e, exc_info=True)
        return api_error(f"local embedding 调试失败: {str(e)}", 500)
    finally:
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def _abandon_inflight_local_model_downloads(model_type: str, variant: str) -> int:
    """Mark any in-flight local_model_download TaskLog for this model/variant as failed.

    Used by force-download so the UI immediately reflects the old task being
    superseded, instead of waiting for the stale Celery mirror loop to notice the
    remote task was aborted.
    """
    now = datetime.now(timezone.utc)
    abandoned = 0
    tasks = TaskLog.query.filter(
        TaskLog.task_type == "local_model_download",
        TaskLog.status.in_(("pending", "running")),
    ).all()
    for task in tasks:
        meta = task.meta or {}
        if meta.get("model_type") != model_type:
            continue
        if str(meta.get("variant") or "") != str(variant or ""):
            continue
        task.status = "failed"
        task.error_message = "被强制重新下载覆盖"
        task.finished_at = now
        merged_meta = dict(meta)
        merged_meta["status_text"] = "已被强制重下覆盖"
        task.meta = merged_meta
        abandoned += 1
    if abandoned:
        db.session.commit()
    return abandoned


@bp.route("/config/local-models/<model_type>/download", methods=["POST"])
@role_required("admin")
def download_local_model(model_type):
    from app.tasks.local_models import download_local_model as download_local_model_task

    if model_type not in {EMBEDDING_MODEL_TYPE, RERANKER_MODEL_TYPE, SIGLIP2_MODEL_TYPE, DINOV3_MODEL_TYPE}:
        return api_error("不支持的模型类型")

    effective_config = get_effective_config(current_app.config)
    data = request.get_json() or {}
    force = bool(data.get("force"))
    variant = data.get("variant") if has_model_variants(model_type) else None
    try:
        spec = get_local_model_spec(effective_config, model_type, variant=variant)
    except ValueError as e:
        return api_error(str(e))

    target_path = spec["path"]
    if not target_path:
        return api_error("模型下载路径未配置")

    if force:
        _abandon_inflight_local_model_downloads(model_type, spec["variant"])

    download_local_model_task.delay(model_type, spec["variant"] or None, force=force)
    return api_ok({
        "message": f"已提交 {spec['label']}" + (f" {spec['variant']}" if spec["variant"] else "") + (" 模型强制下载任务" if force else " 模型下载任务"),
        "model_type": model_type,
        "variant": spec["variant"],
        "repo_id": spec["repo_id"],
        "target_path": target_path,
        "force": force,
    })


@bp.route("/config/local-models/<model_type>/activate", methods=["POST"])
@role_required("admin")
def activate_local_model(model_type):
    if model_type not in {EMBEDDING_MODEL_TYPE, RERANKER_MODEL_TYPE, SIGLIP2_MODEL_TYPE, DINOV3_MODEL_TYPE}:
        return api_error("不支持的模型类型")

    data = request.get_json() or {}
    variant = data.get("variant") if has_model_variants(model_type) else None
    try:
        effective_config = get_effective_config(current_app.config)
        spec = get_local_model_spec(effective_config, model_type, variant=variant)
    except ValueError as e:
        return api_error(str(e))

    try:
        remote_result = make_retrieval_client(effective_config).post_json(
            "/v1/models/activate",
            {
                "model_type": model_type,
                "variant": spec["variant"] or None,
            },
        )
    except InferenceServiceError as e:
        return api_error(str(e), getattr(e, "status_code", 502))

    updates = {
        spec["repo_env"]: str(remote_result.get("repo_id") or spec["repo_id"]),
        spec["path_env"]: str(remote_result.get("target_path") or spec["path"]),
    }
    runtime_path = persist_runtime_overrides(current_app.config, updates)
    current_app.config.update(updates)
    current_app.config["LOCAL_RUNTIME_CONFIG_PATH"] = runtime_path
    return api_ok({
        **remote_result,
        "runtime_config_path": runtime_path,
    })


@bp.route("/config/retrieval-pipeline", methods=["POST"])
@role_required("admin")
def activate_retrieval_pipeline():
    data = request.get_json(silent=True) or {}
    pipeline = str(data.get("pipeline") or "").strip().lower()
    if pipeline not in {"qwen", "visual"}:
        return api_error("不支持的检索 pipeline")
    effective_config = get_effective_config(current_app.config)
    try:
        result = make_retrieval_client(effective_config).post_json(
            "/v1/pipeline/activate",
            {"pipeline": pipeline},
        )
    except InferenceServiceError as e:
        return api_error(str(e), getattr(e, "status_code", 502))
    runtime_path = persist_runtime_overrides(current_app.config, {"LOCAL_RETRIEVAL_PIPELINE": pipeline})
    current_app.config["LOCAL_RETRIEVAL_PIPELINE"] = pipeline
    current_app.config["LOCAL_RUNTIME_CONFIG_PATH"] = runtime_path
    return api_ok(result)

"""Admin-only preview, apply, and recomputation status for historical canteen ownership."""

from datetime import datetime, timezone

from flask import Blueprint, current_app, request

from app import db
from app.models import TaskLog
from app.services.consumption_student_relink import TASK_TYPE, RelinkError, apply_relink, preview_relink, queue_batch_relink, relink_job_payload
from app.utils.jwt_utils import api_error, api_ok, role_required

bp = Blueprint("consumption_student_relink", __name__)


@bp.errorhandler(RelinkError)
def relink_error(exc):
    db.session.rollback()
    return api_error(str(exc), exc.status)


def _enqueue(task):
    from app.tasks.nutrition import recompute_relinked_consumption

    task_id = task.id
    try:
        recompute_relinked_consumption.delay(task_id)
    except Exception:
        current_app.logger.exception("Could not enqueue relink refresh %s", task_id)
        # Keep a retryable task if the broker is unavailable.
        TaskLog.query.filter_by(id=task_id, task_type=TASK_TYPE, status="pending").update({
            "status": "failed", "error_count": 1, "finished_at": datetime.now(timezone.utc),
            "error_message": "无法启动批量归属修正，请重试。" if (task.meta or {}).get("batch_pending")
            else "归属已写入，但无法启动营养及报告刷新。请重试刷新。",
        })
        db.session.commit()
    db.session.refresh(task)
    return api_ok(relink_job_payload(task))


@bp.post("/preview")
@role_required("admin")
def preview():
    return api_ok(preview_relink(request.get_json(silent=True)))


@bp.post("/apply")
@role_required("admin")
def apply():
    return _enqueue(apply_relink(request.get_json(silent=True), request.current_user.id))


@bp.post("/batch")
@role_required("admin")
def batch():
    return _enqueue(queue_batch_relink(request.get_json(silent=True), request.current_user.id))


@bp.get("/jobs")
@role_required("admin")
def recent_jobs():
    tasks = TaskLog.query.filter_by(task_type=TASK_TYPE).order_by(TaskLog.id.desc()).limit(10)
    return api_ok([relink_job_payload(task) for task in tasks])


@bp.get("/jobs/<int:task_id>")
@role_required("admin")
def job(task_id):
    task = TaskLog.query.filter_by(id=task_id, task_type=TASK_TYPE).first()
    return api_ok(relink_job_payload(task)) if task else api_error("找不到归属修正任务", 404)


@bp.post("/jobs/<int:task_id>/retry")
@role_required("admin")
def retry(task_id):
    task = TaskLog.query.filter_by(id=task_id, task_type=TASK_TYPE).with_for_update().first()
    if not task:
        return api_error("找不到归属修正任务", 404)
    if task.status != "failed":
        return api_error("只有失败的任务可以重试", 409)
    task.status = "pending"
    task.error_message = None
    task.error_count = 0
    task.finished_at = None
    db.session.commit()
    return _enqueue(task)

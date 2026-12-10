import logging
from collections import defaultdict
from datetime import date, datetime, timezone
from celery_app import celery
from app.models import Student

logger = logging.getLogger(__name__)


@celery.task(name="app.tasks.nutrition.compute_nutrition_log")
def compute_nutrition_log(student_id: int, date_str: str):
    from app.services.nutrition_service import NutritionService
    d = date.fromisoformat(date_str)
    svc = NutritionService()
    svc.compute_daily_log(student_id, d)
    logger.debug(f"Computed nutrition log for student {student_id} on {date_str}")


@celery.task(name="app.tasks.nutrition.recompute_relinked_consumption")
def recompute_relinked_consumption(task_id: int):
    """Apply a queued relink, then refresh affected logs and saved personal reports."""
    from app import db
    from app.models import Report, ReportTypeEnum, TaskLog
    from app.services.consumption_student_relink import TASK_TYPE, write_batch_relink
    from app.services.nutrition_service import NutritionService
    from app.tasks.reports import _prepare_personal_report

    pending = TaskLog.query.filter_by(id=task_id, task_type=TASK_TYPE, status="pending")
    # Hold the claim until commit so a worker crash can safely redeliver the task.
    task = pending.with_for_update(skip_locked=True).first()
    if task is None:
        return
    meta = dict(task.meta or {})
    writing = bool(meta.get("batch_pending"))
    try:
        if writing:
            write_batch_relink(task)
            db.session.commit()
            writing = False
            # A retried task resumes at the refresh phase once ownership is committed.
            task = pending.with_for_update(skip_locked=True).first()
            if task is None:
                return
            meta = dict(task.meta)
        affected_days = defaultdict(set)
        for student_id, day in meta["report_days"]:
            affected_days[student_id].add(date.fromisoformat(day))
        # Serialize refreshes for the same students in a consistent order.
        db.session.query(Student.id).filter(Student.id.in_(affected_days)).order_by(Student.id).with_for_update(key_share=True).all()
        svc = NutritionService()
        for student_id, day in meta["log_days"]:
            svc.compute_daily_log(student_id, date.fromisoformat(day), commit=False)
        days = set().union(*affected_days.values())
        affected_days = {str(student_id): days for student_id, days in affected_days.items()}
        refreshed = 0
        if days:
            reports = Report.query.filter(
                Report.report_type.in_((ReportTypeEnum.personal_weekly, ReportTypeEnum.personal_monthly)),
                Report.target_id.in_(affected_days), Report.period_start <= max(days), Report.period_end >= min(days),
            ).order_by(Report.period_start, Report.period_end, Report.id)
            for report in reports:
                if any(report.period_start <= day <= report.period_end for day in affected_days[report.target_id]):
                    _prepare_personal_report(
                        report, report.report_type.value, int(report.target_id), report.period_start, report.period_end, reset_push=False,
                    )
                    refreshed += 1
        task.meta = {**meta, "reports_refreshed": refreshed}
        task.success_count = len(meta["log_days"])
        task.status = "success"
        task.finished_at = datetime.now(timezone.utc)
        db.session.commit()
    except Exception:
        logger.exception("Recomputing relinked consumption failed (task %s)", task_id)
        db.session.rollback()
        pending.update({
            "status": "failed", "error_count": 1, "finished_at": datetime.now(timezone.utc),
            "error_message": "批量归属修正未完成，请重试。" if writing
            else "归属已写入，但营养或报告刷新未完成。请重试刷新。",
        })
        db.session.commit()


@celery.task(name="app.tasks.nutrition.check_all_alerts")
def check_all_alerts():
    from app.services.nutrition_service import NutritionService
    from app.services.dingtalk import DingTalkService
    from flask import current_app
    from app.models import User, RoleEnum
    from app.services.runtime_config import get_effective_config

    cfg = get_effective_config(current_app.config)
    if not cfg.get("NUTRITION_ALERT_NOTIFICATION_ENABLED", True):
        return {"checked": False, "reason": "notification_disabled"}

    svc = NutritionService()
    dt = DingTalkService(cfg)

    students = Student.query.filter_by(is_active=True).all()

    notified = 0
    for student in students:
        try:
            alerts = svc._check_student_alerts(student.id)
            if not alerts:
                continue

            # Notify parents
            parents = User.query.filter(
                User.role == RoleEnum.parent,
                User.is_active.is_(True),
            ).all()

            for parent in parents:
                if student.id not in (parent.student_ids or []):
                    continue
                for alert in alerts:
                    try:
                        dt.send_work_notification(
                            [parent.dingtalk_user_id],
                            {
                                "msgtype": "text",
                                "text": {
                                    "content": f"[营养预警] {student.name}: {alert['message']}"
                                },
                            },
                        )
                        notified += 1
                    except Exception as e:
                        logger.error(f"Failed to notify parent for alert: {e}")
        except Exception as e:
            logger.error(f"Alert check failed for student {student.id}: {e}")
    return {"checked": True, "students": len(students), "notified": notified}

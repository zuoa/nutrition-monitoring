"""Preview and correct student ownership of persisted ZTK canteen transactions."""

import hashlib
import json
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta
from itertools import islice

from flask import current_app

from app import db
from app.models import ConsumptionRecord, MatchResult, MatchStatusEnum, Student, TaskLog
from app.services.runtime_config import get_effective_config
from app.services.student_record_exports import export_timezone
from app.services.ztk_consumption_sync import ZtkConsumptionSyncService, _normalize_text, normalize_ztk_account_number

TASK_TYPE = "consumption_student_relink"
MAX_DAYS = 31
MAX_RECORDS = 20_000
PREVIEW_LIMIT = 100
UNMATCHED_SAMPLE_LIMIT = 10
COMPARISON_FIELDS = {"AccountPerCode": ("accountpercode", "percode"), "CardCode": ("cardcode",)}


class RelinkError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def _scope(data):
    if not isinstance(data, dict):
        raise RelinkError("请选择要核对的开始和结束日期")
    try:
        start = date.fromisoformat(data.get("date_from"))
        end = date.fromisoformat(data.get("date_to"))
        if not 0 <= (end - start).days < MAX_DAYS or end == date.max:
            raise ValueError
    except (ValueError, TypeError):
        raise RelinkError(f"请选择有效日期，每次最多核对 {MAX_DAYS} 天") from None
    enrollment = data.get("enrollment_student_no", "")
    if not isinstance(enrollment, str) or len(enrollment.strip()) > 64 or "\x00" in enrollment:
        raise RelinkError("入学学号必须是最多 64 个字符的文本")
    return start, end, enrollment.strip()


def _source_number(payload, fields, normalize=_normalize_text):
    if not isinstance(payload, dict):
        return None
    numbers = {
        normalize(value)
        for key, value in payload.items()
        if key.casefold() in fields and type(value) in (str, int, float)
    }
    numbers.discard("")
    return numbers.pop() if len(numbers) == 1 else None


def _source_account(payload):
    return _source_number(payload, ("accnum",), normalize_ztk_account_number)


def _unmatched_diagnostics(records, accounts, targets):
    counts_by_field = {"AccNum": Counter(accounts[record.id] for record in records if accounts[record.id])}
    for field, aliases in COMPARISON_FIELDS.items():
        values = (_source_number(record.source_payload, aliases) for record in records)
        counts_by_field[field] = Counter(value for value in values if value)

    coverage = []
    for field, counts in counts_by_field.items():
        enrollment_matches = targets if field == "AccNum" else {
            number for (number,) in db.session.query(Student.enrollment_student_no).filter(Student.enrollment_student_no.in_(counts))
        }
        current_matches = {
            number for (number,) in db.session.query(Student.student_no).filter(Student.student_no.in_(counts))
        }
        coverage.append({
            "field": field, "populated": sum(counts.values()),
            "enrollment_matches": sum(counts[number] for number in enrollment_matches),
            "current_matches": sum(counts[number] for number in current_matches),
        })
    samples = {}
    for record in records:
        account = accounts[record.id]
        if not account or account in targets or account in samples:
            continue
        samples[account] = {
            "transaction_id": record.transaction_id, "AccNum": account,
            **{field: _source_number(record.source_payload, aliases) for field, aliases in COMPARISON_FIELDS.items()},
        }
        if len(samples) == UNMATCHED_SAMPLE_LIMIT:
            break
    return {
        "roster_with_enrollment_number": Student.query.filter(db.func.trim(Student.enrollment_student_no) != "").count(),
        "coverage": coverage, "samples": list(samples.values()),
    }


def _snapshot(data, lock=False):
    start, end, enrollment = _scope(data)
    tz = export_timezone(get_effective_config(current_app.config))
    records_query = ConsumptionRecord.query.filter(
        ConsumptionRecord.source_system == ZtkConsumptionSyncService.SOURCE_SYSTEM,
        ConsumptionRecord.transaction_time >= datetime.combine(start, time.min, tz),
        ConsumptionRecord.transaction_time < datetime.combine(end + timedelta(days=1), time.min, tz),
    )
    if enrollment:
        # Older syncs used student_no for a card, PerCode, or the student's then-current number.
        # Stream the source evidence first so applying a student-scoped preview locks only their rows.
        source_rows = records_query.with_entities(ConsumptionRecord.id, ConsumptionRecord.source_payload).yield_per(500)
        matching_ids = list(islice(
            (record_id for record_id, payload in source_rows if _source_account(payload) == enrollment), MAX_RECORDS + 1,
        ))
        records_query = records_query.filter(ConsumptionRecord.id.in_(matching_ids))
    if lock:
        records_query = records_query.populate_existing().with_for_update()
    records = records_query.order_by(ConsumptionRecord.id).limit(MAX_RECORDS + 1).all()
    if len(records) > MAX_RECORDS:
        raise RelinkError(f"该范围流水超过 {MAX_RECORDS:,} 条，请缩短日期或指定入学学号")

    accounts = {record.id: _source_account(record.source_payload) for record in records}
    if enrollment:
        records = [record for record in records if accounts[record.id] == enrollment]

    by_record = defaultdict(list)
    matches_query = MatchResult.query.filter(MatchResult.consumption_record_id.in_([row.id for row in records]))
    if lock:
        matches_query = matches_query.populate_existing().with_for_update()
    for match in matches_query.order_by(MatchResult.id):
        by_record[match.consumption_record_id].append(match)

    numbers = {accounts[record.id] for record in records if accounts[record.id]}
    targets_query = Student.query.filter(Student.enrollment_student_no.in_(numbers))
    if lock:
        targets_query = targets_query.populate_existing().with_for_update(read=True)
    targets = {student.enrollment_student_no: student for student in targets_query.order_by(Student.id)}
    owner_ids = {record.student_id for record in records if record.student_id is not None}
    owner_ids.update(match.student_id for matches in by_record.values() for match in matches if match.student_id is not None)
    owners = {
        student.id: {"id": student.id, "name": student.name, "student_no": student.student_no}
        for student in Student.query.filter(Student.id.in_(owner_ids))
    }

    counts = Counter(total=len(records))
    entries = {"fill": [], "conflict": []}
    candidates = {}
    checksum = hashlib.sha256(json.dumps([start.isoformat(), end.isoformat(), enrollment, str(tz)]).encode())
    for record in records:
        account = accounts[record.id]
        target = targets.get(account)
        matches = by_record[record.id]
        owner_ids = {value for value in (record.student_id, *(match.student_id for match in matches)) if value is not None}
        owner_labels = [owners.get(student_id, {"id": student_id, "name": None, "student_no": None}) for student_id in sorted(owner_ids)]
        timestamp = record.transaction_time
        local = timestamp.astimezone(tz) if timestamp.tzinfo else timestamp.replace(tzinfo=tz)
        if account is None:
            action = "source_unverified"
        elif target is None:
            action = "unmatched"
        elif owner_ids - {target.id}:
            action = "conflict"
        elif record.student_id is None or any(match.student_id is None for match in matches):
            action = "fill"
        else:
            action = "unchanged"
        counts[action] += 1
        checksum.update(json.dumps([
            record.id, record.transaction_id, record.student_no, account, local.isoformat(), record.student_id,
            owner_labels, (target.id, target.name, target.student_no) if target else None,
            [(match.id, match.student_id, match.image_id, str(match.match_date), match.status, match.is_manual, match.confirmed_by) for match in matches],
        ], ensure_ascii=False).encode())
        if action not in entries:
            continue
        candidates[record.id] = (action, record, target, matches, owner_ids, local.date())
        if len(entries[action]) < PREVIEW_LIMIT:
            entries[action].append({
                "id": record.id, "transaction_id": record.transaction_id, "transaction_time": local.isoformat(),
                "account_number": account, "previous_students": owner_labels,
                "target_student": {"id": target.id, "name": target.name, "student_no": target.student_no},
                "has_match": bool(matches),
            })
    result = {
        "summary": {key: counts[key] for key in ("total", "fill", "conflict", "unmatched", "source_unverified", "unchanged")},
        **entries, "preview_token": checksum.hexdigest(), "timezone": str(tz),
    }
    if not lock and counts["unmatched"]:
        result["unmatched_diagnostics"] = _unmatched_diagnostics(records, accounts, targets)
    return result, candidates


def preview_relink(data):
    return _snapshot(data)[0]


def apply_relink(data, operator_id):
    start, end, enrollment = _scope(data)
    token = data.get("preview_token")
    fill = data.get("link_missing", True)
    conflict_ids = data.get("conflict_ids", [])
    if not isinstance(token, str) or len(token) != 64:
        raise RelinkError("请先预览再确认写入")
    if type(fill) is not bool or not isinstance(conflict_ids, list) or len(conflict_ids) > PREVIEW_LIMIT or any(type(value) is not int for value in conflict_ids):
        raise RelinkError("待确认的流水编号无效")
    preview, candidates = _snapshot(data, lock=True)
    if preview["preview_token"] != token:
        raise RelinkError("流水或学生档案已变化，请重新预览", 409)
    conflicts = set(conflict_ids)
    if not conflicts <= {entry["id"] for entry in preview["conflict"]}:
        raise RelinkError("只能确认本次预览中列出的冲突流水")

    report_days = set()
    log_days = set()
    approved = []
    counts = Counter()
    for record_id, (action, record, target, matches, previous, record_day) in candidates.items():
        if not (action == "fill" and fill or record_id in conflicts):
            continue
        if action == "conflict":
            approved.append({"record_id": record_id, "previous_student_id": record.student_id, "target_student_id": target.id,
                             "matches": [[match.id, match.student_id] for match in matches]})
        counts[action] += 1
        affected_students = previous | {target.id}
        report_days.update((student_id, record_day.isoformat()) for student_id in affected_students)
        if record.student_id != target.id:
            record.student_id = target.id
            record.student_name = target.name
        for match in matches:
            if match.match_date and match.status in (MatchStatusEnum.matched, MatchStatusEnum.confirmed):
                log_days.update((student_id, match.match_date.isoformat()) for student_id in affected_students)
            match.student_id = target.id
    if not counts:
        raise RelinkError("没有选中可更新的流水")

    report_days.update(log_days)
    task = TaskLog(
        task_type=TASK_TYPE, task_date=start, status="pending", total_count=len(log_days),
        meta={
            "date_from": start.isoformat(), "date_to": end.isoformat(), "enrollment_student_no": enrollment,
            "operator_id": operator_id, "filled": counts["fill"], "moved": counts["conflict"],
            "approved_conflicts": approved, "report_days": sorted(report_days), "log_days": sorted(log_days),
        },
    )
    db.session.add(task)
    db.session.commit()
    return task


def relink_job_payload(task):
    meta = task.meta or {}
    return {
        "id": task.id, "status": task.status, "filled": meta.get("filled", 0), "moved": meta.get("moved", 0),
        "date_from": meta.get("date_from"), "date_to": meta.get("date_to"),
        "logs_recomputed": task.success_count or 0, "reports_refreshed": meta.get("reports_refreshed", 0),
        "error_message": task.error_message,
    }

"""学生 API：查询、本地维护、导入与监护人。"""
from io import BytesIO

from flask import Blueprint, current_app, request, send_file

from app import db
from app.utils.jwt_utils import role_required, login_required, api_ok, api_error
from app.utils.pagination import paginated_response
from app.modules.students.services import student_service

bp = Blueprint("students", __name__)


def _uploaded_student_file():
    if "file" not in request.files:
        raise student_service.StudentManagementError("请上传文件")
    file = request.files["file"]
    ext = file.filename.rsplit(".", 1)[-1].lower() if "." in file.filename else ""
    if ext not in ("csv", "xls", "xlsx"):
        raise student_service.StudentManagementError("仅支持 CSV、XLS、XLSX 格式")
    return file.read(), ext


def _remove_missing_option():
    value = request.form.get("remove_missing", "false").strip().lower()
    if value not in {"true", "false", "1", "0"}:
        raise student_service.StudentManagementError("remove_missing 必须为 true 或 false")
    return value in {"true", "1"}


@bp.route("", methods=["GET"])
@bp.route("/", methods=["GET"])
@role_required("admin", "teacher", "grade_leader", "parent")
def list_students():
    user = request.current_user
    args = request.args.to_dict()
    include_latest_report = str(args.pop("include_latest_report", "")).lower() in {"1", "true", "yes"}
    try:
        items, total, page, page_size = student_service.list_students(user, args, include_latest_report)
    except student_service.StudentManagementError as exc:
        return api_error(str(exc), exc.status_code)
    return api_ok(paginated_response(items, total, page, page_size))


@bp.route("", methods=["POST"])
@bp.route("/", methods=["POST"])
@role_required("admin")
def create_student():
    try:
        student = student_service.create_student(request.get_json() or {})
        return api_ok(student.to_dict())
    except student_service.StudentManagementError as exc:
        return api_error(str(exc), exc.status_code)


@bp.post("/sync-measurements")
@role_required("admin")
def sync_student_measurements():
    from app.modules.students.services.student_measurement_service import sync_student_measurements as sync_measurements

    try:
        summary = sync_measurements()
        db.session.commit()
        return api_ok(summary, message="身高体重同步完成")
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Student BMI measurement sync failed")
        return api_error("身高体重同步失败，请稍后重试", 500)


@bp.route("/import-template", methods=["GET"])
@role_required("admin")
def download_student_import_template():
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "学生名单"
    sheet.append(["学号", "姓名", "学校", "校区", "学段", "年级", "班级", "消费卡号", "性别", "出生年月日", "年龄", "入学学号"])
    sheet.append(["2026001", "示例学生", "示范学校", "本部", "初中部", "七年级", "七年级（1）班", "", "女", "2014-01-01", "", ""])
    for column in ("A", "L"):
        sheet.column_dimensions[column].number_format = "@"
        sheet[f"{column}2"].number_format = "@"
    instructions = workbook.create_sheet("填写说明")
    instructions.append(["学号填写当前学号，入学学号填写食堂使用的高一入学学号。两列请按文本填写，以保留前导零（如 001234）。"])
    instructions.append(["首次补录时请填写系统中已有的现学号；后续换号时，用已登记的入学学号和新的现学号定位并更新原档案。"])
    instructions.append(["入学学号留空不会清除已登记的号码。如需修正，请在学生档案中编辑。"])
    output = BytesIO()
    workbook.save(output)
    output.seek(0)
    return send_file(
        output,
        as_attachment=True,
        download_name="学生导入模板.xlsx",
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


@bp.route("/import/preview", methods=["POST"])
@role_required("admin")
def preview_student_import():
    from app.modules.students.services.student_import_service import StudentImportError, StudentImportService
    try:
        content, ext = _uploaded_student_file()
        return api_ok(StudentImportService().preview_file(content, ext, remove_missing=_remove_missing_option()))
    except (student_service.StudentManagementError, StudentImportError) as exc:
        return api_error(str(exc), exc.status_code)
    except Exception as exc:
        return api_error(f"读取导入文件失败：{exc}")


@bp.route("/import/apply", methods=["POST"])
@role_required("admin")
def apply_student_import():
    from app.modules.students.services.student_import_service import (
        StudentImportError,
        StudentImportService,
    )
    try:
        content, ext = _uploaded_student_file()
        return api_ok(StudentImportService().import_file(
            content, ext,
            remove_missing=_remove_missing_option(),
            preview_token=request.form.get("preview_token"),
        ))
    except (student_service.StudentManagementError, StudentImportError) as exc:
        status_code = getattr(exc, "status_code", 400)
        return api_error(str(exc), status_code)
    except Exception as exc:
        return api_error(f"导入失败：{exc}")


@bp.route("/<int:student_id>", methods=["GET"])
@login_required
def get_student(student_id):
    student = student_service.get_student(student_id)
    if not student:
        return api_error("学生不存在", 404)
    denied = _check_view_permission(request.current_user, student)
    if denied:
        return denied
    return api_ok(student.to_dict())


@bp.route("/<int:student_id>", methods=["PUT"])
@role_required("admin")
def update_student(student_id):
    data = request.get_json() or {}
    try:
        student = student_service.update_student(student_id, data)
    except student_service.StudentManagementError as exc:
        return api_error(str(exc), exc.status_code)
    if not student:
        return api_error("学生不存在", 404)
    return api_ok(student.to_dict())


@bp.route("/<int:student_id>", methods=["DELETE"])
@role_required("admin")
def delete_student(student_id):
    student = student_service.delete_student(student_id)
    if not student:
        return api_error("学生不存在", 404)
    return api_ok(student.to_dict())


@bp.route("/<int:student_id>/guardians", methods=["GET"])
@role_required("admin", "teacher", "grade_leader", "parent")
def student_guardians(student_id):
    student = student_service.get_student(student_id)
    if not student:
        return api_error("学生不存在", 404)
    denied = _check_view_permission(request.current_user, student)
    if denied:
        return denied
    return api_ok([g.to_dict() for g in student_service.list_guardians(student_id)])


@bp.route("/<int:student_id>/guardians", methods=["POST"])
@role_required("admin")
def create_student_guardian(student_id):
    try:
        guardian = student_service.create_guardian(student_id, request.get_json() or {})
        return api_ok(guardian.to_dict())
    except student_service.StudentManagementError as exc:
        return api_error(str(exc), exc.status_code)


@bp.route("/<int:student_id>/guardians/<int:guardian_id>", methods=["PUT"])
@role_required("admin")
def update_student_guardian(student_id, guardian_id):
    try:
        guardian = student_service.update_guardian(
            student_id,
            guardian_id,
            request.get_json() or {},
        )
        return api_ok(guardian.to_dict())
    except student_service.StudentManagementError as exc:
        return api_error(str(exc), exc.status_code)


@bp.route("/<int:student_id>/guardians/<int:guardian_id>", methods=["DELETE"])
@role_required("admin")
def delete_student_guardian(student_id, guardian_id):
    try:
        student_service.delete_guardian(student_id, guardian_id)
        return api_ok({"deleted": True})
    except student_service.StudentManagementError as exc:
        return api_error(str(exc), exc.status_code)


def _check_view_permission(user, student):
    """返回 api_error 响应（无权）或 None（通过）。"""
    role = user.role.value if user.role else None
    if role == "admin":
        return None
    if role == "parent":
        if student.id not in (user.student_ids or []):
            return api_error("无权访问该学生数据", 403)
    elif role == "teacher":
        if student.class_id not in (user.managed_class_ids or []):
            return api_error("无权访问该学生数据", 403)
    elif role == "grade_leader":
        grade_id = student.class_.grade_id if student.class_ and student.class_.grade else None
        if grade_id not in (user.managed_grade_ids or []):
            return api_error("无权访问该学生数据", 403)
    return None

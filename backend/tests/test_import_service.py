import os
import sys
import types
import unittest
from datetime import datetime
from io import BytesIO

from flask import Flask
from openpyxl import Workbook


BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

if "flask_migrate" not in sys.modules:
    flask_migrate = types.ModuleType("flask_migrate")

    class _Migrate:
        def init_app(self, *args, **kwargs):
            return None

    flask_migrate.Migrate = _Migrate
    sys.modules["flask_migrate"] = flask_migrate

if "pythonjsonlogger" not in sys.modules:
    pythonjsonlogger = types.ModuleType("pythonjsonlogger")
    jsonlogger = types.ModuleType("jsonlogger")

    class _JsonFormatter:
        def __init__(self, *args, **kwargs):
            pass

    jsonlogger.JsonFormatter = _JsonFormatter
    pythonjsonlogger.jsonlogger = jsonlogger
    sys.modules["pythonjsonlogger"] = pythonjsonlogger

if "redis" not in sys.modules:
    redis = types.ModuleType("redis")
    redis.from_url = lambda *args, **kwargs: object()
    sys.modules["redis"] = redis

try:
    import chardet  # noqa: F401
except ImportError:
    chardet = types.ModuleType("chardet")
    chardet.detect = lambda content: {"encoding": "gbk"}
    sys.modules["chardet"] = chardet

from app import db  # noqa: E402
import app.models  # noqa: F401,E402
from app.models import ConsumptionRecord, Student  # noqa: E402
import app.services.import_service as import_service  # noqa: E402
from app.services.import_service import ConsumptionImportService  # noqa: E402


class ConsumptionImportServiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = Flask(__name__)
        cls.app.config.update(
            SQLALCHEMY_DATABASE_URI="sqlite:///:memory:",
            SQLALCHEMY_TRACK_MODIFICATIONS=False,
        )
        db.init_app(cls.app)
        cls.app_context = cls.app.app_context()
        cls.app_context.push()
        db.create_all()

    @classmethod
    def tearDownClass(cls):
        db.session.remove()
        db.drop_all()
        cls.app_context.pop()

    def setUp(self):
        import_service.chardet.detect = lambda content: {"encoding": "gbk"}
        ConsumptionRecord.query.delete()
        Student.query.delete()
        db.session.commit()

    def tearDown(self):
        db.session.rollback()

    def test_suggest_mapping_supports_card_account_export_columns(self):
        svc = ConsumptionImportService()

        mapping = svc._suggest_mapping(["帐号", "姓名", "交易金额", "钱包流水号", "交易时间"])

        self.assertEqual(
            mapping,
            {
                "student_id": "帐号",
                "student_name": "姓名",
                "transaction_time": "交易时间",
                "amount": "交易金额",
                "transaction_id": "钱包流水号",
            },
        )

    def test_suggest_mapping_supports_download_template_columns(self):
        svc = ConsumptionImportService()

        mapping = svc._suggest_mapping([
            "学号/消费卡号 *",
            "学生姓名",
            "消费时间 *",
            "消费金额 *",
            "流水号 *",
            "通道 *",
        ])

        self.assertEqual(
            mapping,
            {
                "student_id": "学号/消费卡号 *",
                "student_name": "学生姓名",
                "transaction_time": "消费时间 *",
                "amount": "消费金额 *",
                "transaction_id": "流水号 *",
                "channel_id": "通道 *",
            },
        )

    def test_suggest_mapping_treats_transaction_location_as_channel(self):
        svc = ConsumptionImportService()

        mapping = svc._suggest_mapping(["帐号", "交易金额", "钱包流水号", "交易时间", "交易地点"])

        self.assertEqual(mapping["channel_id"], "交易地点")

    def test_import_file_normalizes_negative_amount_and_wallet_serial(self):
        db.session.add(Student(student_no="230502", name="柴浚尘", class_id="2023-8"))
        db.session.commit()

        content = (
            "帐号,姓名,交易金额,钱包流水号,交易时间,通道\n"
            "230502,柴浚尘,-7,3794,2026/03/24 06:12:20\t,CH1\n"
        ).encode("gbk")

        svc = ConsumptionImportService()
        result = svc.import_file(content, "csv", "batch001")

        self.assertEqual(result["imported"], 1)
        self.assertEqual(result["skipped_duplicates"], 0)
        self.assertEqual(result["errors"], [])

        record = ConsumptionRecord.query.one()
        self.assertEqual(record.student_no, "230502")
        self.assertEqual(record.student_name, "柴浚尘")
        self.assertEqual(float(record.amount), 7.0)
        self.assertEqual(record.transaction_id, "wallet:230502:3794")
        self.assertEqual(record.channel_id, "CH1")
        self.assertIsNotNone(record.student_id)

    def test_csv_import_preserves_unmapped_columns_and_original_cell_text(self):
        content = (
            "帐号,交易金额,钱包流水号,交易时间,通道, AccNum ,备注,备注,\n"
            "000123,-7.00,003794,2026/03/24 06:12:20,CH1,000045,NA,\"  值,原文  \",\n"
        ).encode("gbk")
        svc = ConsumptionImportService()

        preview = svc.preview(content, "csv")
        result = svc.import_file(content, "csv", "raw-csv", preview["suggested_mapping"])

        self.assertIn("AccNum", preview["columns"])
        self.assertEqual(preview["preview_rows"][0]["备注"], "")
        self.assertEqual((result["imported"], result["errors"]), (1, []))
        record = ConsumptionRecord.query.one()
        self.assertEqual((record.transaction_id, record.student_no), ("wallet:000123:003794", "000123"))
        self.assertEqual(record.source_payload["file_columns"], [
            ["帐号", "000123"], ["交易金额", "-7.00"], ["钱包流水号", "003794"],
            ["交易时间", "2026/03/24 06:12:20"], ["通道", "CH1"], [" AccNum ", "000045"],
            ["备注", "NA"], ["备注", "  值,原文  "], ["", ""],
        ])

    def test_csv_import_preserves_values_when_header_has_fewer_fields(self):
        content = (
            "标记,学号,消费时间,金额,流水号,通道\n"
            "旧导出,保留,001234,2026-09-02 12:00:00,10,csv-extra,CH1\n"
        ).encode("gbk")

        result = ConsumptionImportService().import_file(content, "csv", "raw-extra-field")

        self.assertEqual((result["imported"], result["errors"]), (1, []))
        record = ConsumptionRecord.query.one()
        self.assertEqual((record.student_no, record.transaction_id, record.channel_id), ("001234", "csv-extra", "CH1"))
        self.assertEqual(record.source_payload["file_columns"], [
            ["标记", "旧导出"], ["学号", "保留"], ["消费时间", "001234"], ["金额", "2026-09-02 12:00:00"],
            ["流水号", "10"], ["通道", "csv-extra"], ["", "CH1"],
        ])

    def test_excel_import_preserves_cell_values_for_each_imported_row(self):
        workbook = Workbook()
        sheet = workbook.active
        sheet.append(["学号", "消费金额", "流水号", "消费时间", "通道", "AccNum", "额外字段", "空列"])
        sheet.append(["000123", -7.5, "00001", datetime(2026, 3, 24, 6, 12), "CH1", "000045", "NULL", None])
        sheet.append([])
        sheet.append(["000124", -8, "00002", datetime(2026, 3, 24, 6, 13), "CH1", "000046", "原值", None])
        workbook_bytes = BytesIO()
        workbook.save(workbook_bytes)

        result = ConsumptionImportService().import_file(workbook_bytes.getvalue(), "xlsx", "raw-xlsx")

        self.assertEqual((result["imported"], result["errors"]), (2, [{"row": 3, "error": "必填字段缺失"}]))
        first, second = ConsumptionRecord.query.order_by(ConsumptionRecord.transaction_id).all()
        self.assertEqual((first.transaction_id, second.transaction_id), ("00001", "00002"))
        self.assertEqual(first.source_payload["file_columns"], [
            ["学号", "000123"], ["消费金额", "-7.5"], ["流水号", "00001"],
            ["消费时间", "2026-03-24 06:12:00"], ["通道", "CH1"],
            ["AccNum", "000045"], ["额外字段", "NULL"], ["空列", ""],
        ])
        self.assertEqual(second.source_payload["file_columns"][5:], [["AccNum", "000046"], ["额外字段", "原值"], ["空列", ""]])

    def test_import_enrollment_header_uses_enrollment_number_only_and_keeps_wallet_dedup(self):
        student_a = Student(student_no="100", enrollment_student_no="00200", name="甲")
        student_b = Student(student_no="00200", card_no="00300", name="乙")
        student_c = Student(student_no="00300", name="丙")
        db.session.add_all([student_a, student_b, student_c])
        db.session.commit()
        content = (
            "入学学号,学号,姓名,交易金额,钱包流水号,交易时间,通道\n"
            "00200,00200,甲原名,-7,3794,2026/03/24 06:12:20,CH1\n"
            "00300,00300,来源姓名,-8,3794,2026/03/24 06:13:20,CH1\n"
        ).encode("gbk")
        svc = ConsumptionImportService()

        mapping = svc.preview(content, "csv")["suggested_mapping"]
        self.assertEqual(mapping["enrollment_student_no"], "入学学号")
        self.assertNotIn("student_id", mapping)
        first = svc.import_file(content, "csv", "enrollment")
        second = svc.import_file(content, "csv", "enrollment-repeat", mapping)

        self.assertEqual((first["imported"], first["skipped_duplicates"], first["errors"]), (2, 0, []))
        self.assertEqual((second["imported"], second["skipped_duplicates"], second["errors"]), (0, 2, []))
        linked, missing = ConsumptionRecord.query.order_by(ConsumptionRecord.student_no).all()
        self.assertEqual((linked.student_id, linked.student_no, linked.student_name), (student_a.id, "00200", "甲原名"))
        self.assertEqual((missing.student_id, missing.student_no, missing.student_name), (None, "00300", "来源姓名"))
        self.assertEqual(linked.transaction_id, "wallet:00200:3794")
        self.assertEqual(missing.transaction_id, "wallet:00300:3794")

    def test_legacy_import_links_unique_school_or_card_number_only(self):
        student_a = Student(student_no="100", card_no="100", name="甲")
        student_b = Student(student_no="200", enrollment_student_no="100", card_no="card", name="乙")
        student_c = Student(student_no="300", card_no="shared", name="丙")
        student_d = Student(student_no="400", card_no="shared", name="丁")
        student_e = Student(student_no="500", card_no="300", name="戊")
        db.session.add_all([student_a, student_b, student_c, student_d, student_e])
        db.session.commit()
        content = (
            "学号,姓名,交易金额,流水号,交易时间,通道\n"
            "100,现学号,-7,tx1,2026/03/24 06:12:20,CH1\n"
            "card,卡号,-8,tx2,2026/03/24 06:13:20,CH1\n"
            "shared,重复卡号,-9,tx3,2026/03/24 06:14:20,CH1\n"
            "300,学号卡号冲突,-10,tx4,2026/03/24 06:15:20,CH1\n"
        ).encode("gbk")

        result = ConsumptionImportService().import_file(content, "csv", "legacy")

        self.assertEqual((result["imported"], result["errors"]), (4, []))
        school_no, card_no, duplicate_card, mixed = ConsumptionRecord.query.order_by(ConsumptionRecord.transaction_id).all()
        self.assertEqual(school_no.student_id, student_a.id)
        self.assertEqual(card_no.student_id, student_b.id)
        self.assertEqual((duplicate_card.student_id, duplicate_card.student_no, duplicate_card.student_name), (None, "shared", "重复卡号"))
        self.assertIsNone(mixed.student_id)

    def test_import_file_preserves_channel_text_after_trimming_whitespace(self):
        content = (
            "帐号,姓名,交易金额,钱包流水号,交易时间,交易地点\n"
            "230502,柴浚尘,-7,3794,2026/03/24 06:12:20,\"  ch01 \n\"\n"
        ).encode("gbk")

        svc = ConsumptionImportService()
        result = svc.import_file(content, "csv", "batch-preserve-channel")

        self.assertEqual(result["imported"], 1)
        self.assertEqual(result["errors"], [])
        self.assertEqual(ConsumptionRecord.query.one().channel_id, "ch01")

    def test_import_file_filters_by_channel_text_without_conversion(self):
        content = (
            "帐号,姓名,交易金额,钱包流水号,交易时间,交易地点\n"
            "230502,柴浚尘,-7,3794,2026/03/24 06:12:20,ch01\n"
            "230503,李四,-8,3795,2026/03/24 06:15:20,ch02\n"
            "230504,王五,-9,3796,2026/03/24 06:18:20,01\n"
        ).encode("gbk")

        svc = ConsumptionImportService()
        result = svc.import_file(
            content,
            "csv",
            "batch-filter-channel-text",
            allowed_locations=["ch01"],
        )

        self.assertEqual(result["imported"], 1)
        self.assertEqual(result["skipped_by_location"], 2)
        self.assertEqual(result["errors"], [])
        self.assertEqual(ConsumptionRecord.query.one().channel_id, "ch01")

    def test_map_row_treats_naive_transaction_time_as_configured_local_timezone(self):
        self.app.config["VIDEO_TIMEZONE"] = "Asia/Shanghai"
        svc = ConsumptionImportService()

        record, _ = svc._map_row(
            {
                "帐号": "230502",
                "姓名": "柴浚尘",
                "交易金额": "-7",
                "钱包流水号": "3794",
                "交易时间": "2026/03/24 06:12:20",
                "通道": "1",
            },
            {
                "student_id": "帐号",
                "student_name": "姓名",
                "transaction_time": "交易时间",
                "amount": "交易金额",
                "transaction_id": "钱包流水号",
                "channel_id": "通道",
            },
            "batch-local-time",
        )

        self.assertEqual(record.transaction_time.hour, 6)
        self.assertEqual(str(record.transaction_time.tzinfo), "Asia/Shanghai")

    def test_import_file_skips_duplicate_when_legacy_raw_wallet_id_exists(self):
        db.session.add(
            ConsumptionRecord(
                student_no="230502",
                student_name="柴浚尘",
                transaction_time=datetime(2026, 3, 24, 6, 12, 20),
                amount=7.0,
                transaction_id="3794",
                import_batch="legacy001",
            )
        )
        db.session.commit()

        content = (
            "帐号,姓名,交易金额,钱包流水号,交易时间,通道\n"
            "230502,柴浚尘,-7,3794,2026/03/24 06:12:20\t,1\n"
        ).encode("gbk")

        svc = ConsumptionImportService()
        result = svc.import_file(content, "csv", "batch002")

        self.assertEqual(result["imported"], 0)
        self.assertEqual(result["skipped_duplicates"], 1)
        self.assertEqual(ConsumptionRecord.query.count(), 1)

    def test_import_file_skips_duplicate_when_old_timestamp_wallet_id_exists(self):
        db.session.add(
            ConsumptionRecord(
                student_no="230502",
                student_name="柴浚尘",
                transaction_time=datetime(2026, 3, 24, 6, 12, 20),
                amount=7.0,
                transaction_id="wallet:230502:20260324061220:3794",
                import_batch="legacy002",
            )
        )
        db.session.commit()

        content = (
            "帐号,姓名,交易金额,钱包流水号,交易时间,通道\n"
            "230502,柴浚尘,-7,3794,2026/03/24 06:12,1\n"
        ).encode("gbk")

        svc = ConsumptionImportService()
        result = svc.import_file(content, "csv", "batch003")

        self.assertEqual(result["imported"], 0)
        self.assertEqual(result["skipped_duplicates"], 1)
        self.assertEqual(ConsumptionRecord.query.count(), 1)

    def test_import_file_filters_by_allowed_locations(self):
        content = (
            "帐号,姓名,交易金额,钱包流水号,交易时间,交易地点\n"
            "230502,柴浚尘,-7,3794,2026/03/24 06:12:20,一食堂一楼\n"
            "230503,李四,-8,3795,2026/03/24 06:15:20,校外超市\n"
        ).encode("gbk")

        svc = ConsumptionImportService()
        result = svc.import_file(
            content,
            "csv",
            "batch004",
            allowed_locations=["一食堂一楼"],
        )

        self.assertEqual(result["imported"], 1)
        self.assertEqual(result["skipped_duplicates"], 0)
        self.assertEqual(result["skipped_by_location"], 1)
        self.assertEqual(result["errors"], [])
        self.assertEqual(ConsumptionRecord.query.count(), 1)
        self.assertEqual(ConsumptionRecord.query.one().transaction_id, "wallet:230502:3794")
        self.assertEqual(ConsumptionRecord.query.one().channel_id, "一食堂一楼")

    def test_import_file_requires_channel_mapping_when_filter_enabled(self):
        content = (
            "帐号,姓名,交易金额,钱包流水号,交易时间\n"
            "230502,柴浚尘,-7,3794,2026/03/24 06:12:20\n"
        ).encode("gbk")

        svc = ConsumptionImportService()

        with self.assertRaisesRegex(ValueError, "通道字段"):
            svc.import_file(
                content,
                "csv",
                "batch005",
                allowed_locations=["一食堂一楼"],
            )


if __name__ == "__main__":
    unittest.main()

import hashlib
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

import payroll
from app import Application, Handler
from scripts.build import allocate


class PayrollTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.database = Path(self.temp.name) / "sample.sqlite3"
        self.package = payroll.make_package("2026-01", "2026-03")

    def test_calendar_rollover(self):
        self.assertEqual(payroll.periods("2025-12", "2026-02"), ["2025-12", "2026-01", "2026-02"])

    def test_missing_period(self):
        with self.assertRaisesRegex(payroll.PayrollError, "2026-04"):
            payroll.make_package("2026-01", "2026-04")

    def test_export_summary(self):
        summary = payroll.summarize(payroll.inspect_package(self.package))
        self.assertEqual([row["count"] for row in summary], [4, 4, 4])
        self.assertEqual([row["total"] for row in summary], [518000, 520000, 522000])

    def test_integrity_rejects_changed_amount(self):
        self.package["rows"][0][3] += 1
        with self.assertRaisesRegex(payroll.PayrollError, "整合性"):
            payroll.inspect_package(self.package)

    def test_reject_duplicate_keys(self):
        self.package["rows"].append(self.package["rows"][0])
        with self.assertRaisesRegex(payroll.PayrollError, "重複"):
            payroll.inspect_package(self.package)

    def test_import_selected_periods_and_retry(self):
        months = ["2026-01", "2026-03"]
        self.assertEqual(payroll.import_package(self.database, self.package, months), {"inserted": 8, "existing": 0})
        self.assertEqual(payroll.import_package(self.database, self.package, months), {"inserted": 0, "existing": 8})
        self.assertTrue(payroll.verify_target(self.database, self.package, months)["matched"])
        self.assertFalse(payroll.verify_target(self.database, self.package, ["2026-02"])["matched"])

    def test_import_rolls_back_on_conflict(self):
        payroll.import_package(self.database, self.package, ["2026-02"])
        envelope = dict(self.package)
        envelope.pop("sha256")
        next(row for row in envelope["rows"] if row[0] == "2026-02")[3] += 1
        checksum = hashlib.sha256(payroll.canonical(envelope)).hexdigest()
        with self.assertRaisesRegex(payroll.PayrollError, "既存明細"):
            payroll.import_package(self.database, {**envelope, "sha256": checksum}, ["2026-01", "2026-02"])
        with closing(payroll.open_target(self.database)) as db:
            self.assertEqual(db.execute("SELECT DISTINCT month FROM payroll").fetchall(), [("2026-02",)])

    def test_readback_detects_extra_record(self):
        payroll.import_package(self.database, self.package, ["2026-01"])
        with closing(payroll.open_target(self.database)) as db, db:
            db.execute("INSERT INTO payroll VALUES ('2026-01','0009','BASE',1)")
        self.assertFalse(payroll.verify_target(self.database, self.package, ["2026-01"])["matched"])

    def test_configurations_gate_export_and_import_independently(self):
        handler = object.__new__(Handler)
        with Application(self.database) as handler.server:
            handler.path = "/export"
            with self.assertRaisesRegex(payroll.PayrollError, "V7"):
                handler.execute({})
            handler.path = "/config/source"
            self.assertTrue(handler.execute({"source": payroll.SOURCE})["ready"])
            handler.path = "/export"
            package = handler.execute({"first": "2026-01", "last": "2026-01"})
            handler.path = "/import"
            with self.assertRaisesRegex(payroll.PayrollError, "PHR"):
                handler.execute({"package": package, "target": payroll.TARGET})

    def test_build_sequence_and_rollover(self):
        state = Path(self.temp.name)
        self.assertEqual(allocate(state, "0.0.998"), "0.0.999")
        self.assertEqual(allocate(state, "0.0.998"), "0.1.000")
        self.assertEqual(allocate(state, "0.0.000", "15", "2"), "0.1.501")

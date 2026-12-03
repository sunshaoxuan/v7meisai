import hmac
import unittest
from decimal import Decimal

import postgres_sync as sync
from payroll import PayrollError, canonical


class PackageTests(unittest.TestCase):
    def test_changed_package_and_wrong_signer_are_rejected(self):
        key = b"x" * 32
        body = {"format": 2, "source": sync.SOURCE, "months": ["2026-10"]}
        package = {**body, "signature": hmac.digest(key, canonical(body), "sha256").hex()}
        self.assertEqual(sync.authenticated(package, key), body)
        with self.assertRaises(PayrollError):
            sync.authenticated(package, b"wrong key")
        package["months"] = ["2026-11"]
        with self.assertRaises(PayrollError):
            sync.authenticated(package, key)

    def test_amount_conversion_rejects_rounding_and_overflow(self):
        self.assertEqual(sync.money(Decimal("12.00")), 12)
        self.assertEqual(sync.money(None), 0)
        for value in ("0.5", "NaN", str(2**63)):
            with self.subTest(value=value), self.assertRaises(PayrollError):
                sync.money(value)

    def test_connection_preserves_password_and_requires_valid_port(self):
        base = dict(host="localhost", port="5432", dbname="v7", user="reader", password=" secret ")
        config = sync.connection_settings(base)
        self.assertEqual(config["password"], base["password"])
        self.assertEqual(config["sslmode"], "require")
        with self.assertRaises(PayrollError):
            sync.connection_settings({**base, "port": "70000"})

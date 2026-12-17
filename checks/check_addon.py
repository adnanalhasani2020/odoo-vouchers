import ast
import pathlib
import unittest
from unittest.mock import patch
import tempfile
import os
from runtime_preflight import db_settings, methods, fields_present, source_revision
import xml.etree.ElementTree as ET
from decimal import Decimal, InvalidOperation
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]
ADDON = ROOT / "matjari_vouchers"
for addon in (ADDON, ROOT / "matjari_vouchers_family", ROOT / "matjari_vouchers_business",
              ROOT / "matjari_vouchers_pos", ROOT / "matjari_vouchers_family_pos"):
    for path in addon.rglob("*.py"):
        ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
manifest = ast.literal_eval((ADDON / "__manifest__.py").read_text())
assert set(manifest["depends"]) == {"matjari_merchant_accounts", "account", "web"}
for rel in manifest["data"]:
    ET.parse(ADDON / rel)
tree = ast.parse((ADDON / "models/voucher.py").read_text())
# Isolate pure validator without importing Odoo. This is not an ORM/runtime test.
node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "positive_amount")
ns = {"re": re, "Decimal": Decimal, "InvalidOperation": InvalidOperation,
      "ValidationError": ValueError, "_": lambda x: x}
exec(compile(ast.Module(body=[node], type_ignores=[]), "validator", "exec"), ns)
validate = ns["positive_amount"]


class WorkflowContractTests(unittest.TestCase):
    def test_only_one_financial_approval_route(self):
        api = (ADDON / "controllers/api.py").read_text()
        pages = (ADDON / "views/pages.xml").read_text()
        self.assertIn('"/vouchers/v1/approval/confirm"', api)
        for route in ("/vouchers/v1/post/options", "/vouchers/v1/post/candidates",
                      "/vouchers/v1/post/confirm", "/vouchers/v1/link_payment"):
            self.assertNotIn(route, api)
        self.assertNotIn("Accept request only", pages)
        self.assertNotIn('value="post"', pages)
        self.assertNotIn('value="link"', pages)
        model = (ADDON / "models/voucher.py").read_text()
        self.assertIn("CHECK(state != 'accepted' OR payment_id IS NOT NULL)", model)
        posting = (ADDON / "models/posting.py").read_text()
        self.assertIn("payment.action_post()", posting)
        self.assertIn("with self.env.cr.savepoint():", posting)
        controller = (ADDON / "controllers/pages.py").read_text()
        self.assertIn("account.action_report_payment_receipt", controller)
        self.assertIn("payment.env", controller)


class FamilyContractTests(unittest.TestCase):
    def test_optional_adapter(self):
        addon = ROOT / "matjari_vouchers_family"
        manifest = ast.literal_eval((addon / "__manifest__.py").read_text())
        self.assertEqual(set(manifest["depends"]), {"matjari_vouchers", "matjari_family_sale"})
        self.assertFalse(manifest["auto_install"])
        self.assertEqual(manifest["data"], [])
        model = (addon / "models/voucher.py").read_text()
        self.assertIn("._owned(", model)
        self.assertIn("._settlement_history(", model)
        for operation in (".create(", ".write(", ".unlink(", ".reconcile(", "action_post("):
            self.assertNotIn(operation, model)


class BusinessContractTests(unittest.TestCase):
    def test_optional_native_business_adapter(self):
        addon = ROOT / "matjari_vouchers_business"
        manifest = ast.literal_eval((addon / "__manifest__.py").read_text())
        self.assertEqual(manifest["depends"], ["matjari_vouchers"])
        self.assertFalse(manifest["auto_install"])
        for rel in manifest["data"]:
            ET.parse(addon / rel)
        model = (addon / "models/business.py").read_text()
        self.assertIn("._create_native_payment(", model)
        self.assertIn("._get_matching_native_payment(", model)
        self.assertIn("._native_payment_claimed_ids(", model)
        self.assertIn("UNIQUE(payment_id)", model)
        self.assertIn("._lock_pair(", model)
        self.assertIn("._manager(", model)
        self.assertNotIn('["account.payment"].create(', model)
        self.assertNotIn("action_post(", model)
        self.assertNotIn('"other_payment_id"', model)
        correction = (addon / "models/correction.py").read_text()
        self.assertIn("._matches_native_reversal(", correction)
        self.assertNotIn("action_cancel(", correction)
        settlement = (addon / "models/settlement.py").read_text()
        self.assertIn("._native_settle(", settlement)
        self.assertNotIn(".reconcile(", settlement)
        self.assertIn("._native_batch_confirm(", settlement)
        self.assertIn("with self.env.cr.savepoint():", settlement)
        native = (ADDON / "models/settlement.py").read_text()
        self.assertIn("def _native_batch_plan(", native)
        self.assertIn("def _native_batch_confirm(", native)
        self.assertIn("self._native_settle(voucher, line", native)
        proof = (addon / "models/proof.py").read_text()
        self.assertIn("validate_proof_image(data)", proof)
        self.assertIn("attachment=False", proof)
        self.assertIn("UNIQUE(request_id, sha256)", proof)
        pages = (addon / "controllers/pages.py").read_text()
        self.assertIn("account.action_report_payment_receipt", pages)
        self.assertIn("private, no-store", pages)
        self.assertNotIn(".sudo(", pages)
        for node in ast.walk(ast.parse(pages)):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "route":
                keywords = {kw.arg: kw.value for kw in node.keywords}
                self.assertEqual(ast.literal_eval(keywords["auth"]), "user")
                if "POST" in ast.literal_eval(keywords["methods"]):
                    self.assertIs(ast.literal_eval(keywords["csrf"]), True)
        notifications = (addon / "models/notifications.py").read_text()
        self.assertIn("matjari_notify_accounts", notifications)
        self.assertIn(".message_notify(", notifications)


class RuntimePreflightTests(unittest.TestCase):
    def test_reject_unsafe_database_configuration(self):
        for name, host in (("matjari", "127.0.0.1"),
                           ("voucher_test_01", "production.example"),
                           ("voucher_test_01;DROP", "127.0.0.1")):
            with self.subTest(name=name, host=host):
                with patch.dict(os.environ, {"ODOO_DB": name, "PGHOST": host}, clear=True):
                    with self.assertRaises(ValueError):
                        db_settings()
        with patch.dict(os.environ, {"ODOO_DB": "voucher_test_01", "PGHOST": "127.0.0.1",
                                    "PGPORT": "5432", "PGUSER": "odoo"}, clear=True):
            self.assertEqual(db_settings()["dbname"], "voucher_test_01")

    def test_source_revision_does_not_expose_paths_or_remote_urls(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch("runtime_preflight.subprocess.check_output", side_effect=["a" * 40 + "\n", " M private.py\n"]):
                self.assertEqual(source_revision(pathlib.Path(tmp)), "a" * 40 + " (dirty)")
            with patch("runtime_preflight.subprocess.check_output", return_value="unexpected value"):
                self.assertEqual(source_revision(pathlib.Path(tmp)), "unverified")

    def test_source_contract_rejects_missing_method_and_field(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "model.py"
            path.write_text("class Model:\n    payment_id = None\n    def reconcile(self): pass\n")
            methods(path, {"reconcile": ["self"]})
            fields_present(path, ["payment_id"])
            with self.assertRaises(ValueError):
                methods(path, {"missing": []})
            with self.assertRaises(ValueError):
                methods(path, {"reconcile": ["self", "extra"]})
            with self.assertRaises(ValueError):
                fields_present(path, ["absent"])


class ReminderContractTests(unittest.TestCase):
    def test_opt_in_and_native_cron(self):
        for addon in (ADDON, ROOT / "matjari_vouchers_business"):
            tree = ET.parse(addon / "data/reminders.xml")
            cron = tree.find(".//record")
            self.assertEqual(cron.attrib["model"], "ir.cron")
            self.assertEqual(cron.find("field[@name='active']").attrib["eval"], "False")
            self.assertEqual(cron.find("field[@name='code']").text, "model._cron_voucher_reminders()")
        base = (ADDON / "models/reminders.py").read_text()
        self.assertIn("try_lock_for_update()", base)
        self.assertIn("matjari_notify_accounts", base)
        self.assertIn("default=False", base)
        self.assertIn("mail_notify_force_send=False", base)
        self.assertIn('row.write({"reminder_due_at": False})', base)


class POSContractTests(unittest.TestCase):
    def test_optional_native_pos_adapters(self):
        for name in ("matjari_vouchers_pos", "matjari_vouchers_family_pos"):
            addon = ROOT / name
            manifest = ast.literal_eval((addon / "__manifest__.py").read_text())
            self.assertFalse(manifest["auto_install"])
            model = (addon / "models/voucher.py").read_text()
            for operation in (".create(", ".write(", ".unlink(", ".reconcile(", "action_post(", "add_payment("):
                self.assertNotIn(operation, model)
        model = (ROOT / "matjari_vouchers_pos/models/voucher.py").read_text()
        self.assertIn('payment.payment_method_id.type != "pay_later"', model)
        self.assertIn("._settlement_history(", model)
        self.assertIn("super()._eligible_invoice_line(", model)


class ForeignCurrencyContractTests(unittest.TestCase):
    def test_native_currency_path(self):
        posting = (ADDON / "models/posting.py").read_text()
        settlement = (ADDON / "models/settlement.py").read_text()
        self.assertIn("matjari_voucher_foreign_currency_enabled", posting)
        self.assertIn("currency._get_rates(", posting)
        self.assertIn("rate_date > voucher.payment_date", posting)
        self.assertIn("amount_residual_currency", settlement)
        self.assertIn("direct.exchange_move_id", settlement)
        self.assertIn("(line | target).reconcile()", settlement)
        self.assertNotIn('["account.partial.reconcile"].create(', settlement)


class CrossCurrencyContractTests(unittest.TestCase):
    def test_native_preview_and_confirmation(self):
        code = (ADDON / "models/cross_currency.py").read_text()
        self.assertIn("._prepare_reconciliation_single_partial(", code)
        self.assertIn("(line | target).reconcile()", code)
        self.assertIn('token != plan["token"]', code)
        self.assertIn("with self.env.cr.savepoint():", code)
        self.assertNotIn('["account.partial.reconcile"].create(', code)
        self.assertNotIn('["account.move"].create(', code)


class AmountTests(unittest.TestCase):
    def test_normalization(self):
        self.assertEqual(validate("100.00", 0.01), "100")
        self.assertEqual(validate("0.05", 0.05), "0.05")

    def test_reject_invalid(self):
        for value in (True, 1.0, "0", "-1", "NaN", "Infinity", "1e3", "0.001", "1.02", "1234567890123"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate(value, 0.05)


if __name__ == "__main__":
    unittest.main()

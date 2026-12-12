import ast
import pathlib
import unittest
import xml.etree.ElementTree as ET
from decimal import Decimal, InvalidOperation
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]
ADDON = ROOT / "matjari_vouchers"
for path in ADDON.rglob("*.py"):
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

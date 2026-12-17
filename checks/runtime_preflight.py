"""Check trusted local dependencies and a fresh database before running Odoo.
Does not fetch, publish or change any data. Never pass arbitrary Odoo CLI options.
"""
import ast
import configparser
from contextlib import closing
import getpass
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET


ROOT = Path(__file__).resolve().parents[1]


def required_dir(name):
    value = os.environ.get(name)
    if not value:
        raise ValueError("Set " + name)
    path = Path(value).expanduser().resolve()
    if not path.is_dir():
        raise ValueError("Directory unavailable: " + name)
    return path


def parsed(path):
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def manifest(path, dependencies):
    result = ast.literal_eval((path / "__manifest__.py").read_text(encoding="utf-8"))
    if not result.get("installable") or not result["version"].startswith("20.0.") or not set(dependencies) <= set(result["depends"]):
        raise ValueError("Incompatible manifest: " + path.name)
    for relative in result.get("data", []):
        if not (path / relative).is_file():
            raise ValueError("Manifest resource missing: " + path.name + "/" + relative)


def methods(path, contracts):
    nodes = {n.name: n for n in ast.walk(parsed(path)) if isinstance(n, ast.FunctionDef)}
    for name, expected in contracts.items():
        node = nodes.get(name)
        args = [a.arg for a in node.args.posonlyargs + node.args.args] if node else []
        if node is None or args[:len(expected)] != expected:
            raise ValueError("Incompatible method: " + path.name + ":" + name)


def fields_present(path, names):
    tree = parsed(path)
    found = {n.targets[0].id for n in ast.walk(tree) if isinstance(n, ast.Assign)
             and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name)}
    missing = set(names) - found
    if missing:
        raise ValueError("Fields unavailable: " + path.name + ": " + ", ".join(sorted(missing)))


def validate_sources(mode):
    odoo, phone, merchant = (required_dir(n) for n in ("ODOO_DIR", "PHONE_DIR", "MERCHANT_DIR"))
    release = parsed(odoo / "odoo/release.py")
    version = next(n.value for n in release.body if isinstance(n, ast.Assign)
                   and any(isinstance(t, ast.Name) and t.id == "version_info" for t in n.targets))
    if not isinstance(version, ast.Tuple) or [ast.literal_eval(x) for x in version.elts[:2]] != [20, 0]:
        raise ValueError("Odoo 20.0 checkout required.")
    if not (3, 12) <= sys.version_info[:2] <= (3, 14):
        raise ValueError("Odoo 20 requires supported Python 3.12–3.14.")
    if not (odoo / "odoo-bin").is_file():
        raise ValueError("odoo-bin missing.")
    phone_addon = phone / "matjari_phone_identity"
    merchant_addon = merchant / "matjari_merchant_accounts"
    manifest(phone_addon, ["base", "auth_signup", "portal"])
    manifest(merchant_addon, ["matjari_phone_identity", "mail"])
    methods(merchant_addon / "models/merchant.py", {
        "record_id": ["value"], "_manager": ["self", "company_id"],
        "_customer": ["self"], "_active_relationship": ["self", "user", "company"],
        "_lock": ["self"], "_list": ["self", "company_id", "before_id", "state"],
    })
    # Match real Odoo 20 accounting interfaces used by all voucher adapters.
    payment = odoo / "addons/account/models/account_payment.py"
    fields_present(payment, ["state", "payment_reference", "partner_type", "payment_type",
                              "reconciled_statement_line_ids", "outstanding_account_id",
                              "destination_account_id", "payment_method_line_id"])
    methods(payment, {"action_post": ["self"], "action_print_receipt": ["self"], "action_cancel": ["self"]})
    line = odoo / "addons/account/models/account_move_line.py"
    methods(line, {"reconcile": ["self"],
                   "_prepare_reconciliation_single_partial": ["self", "debit_values", "credit_values"]})
    fields_present(line, ["amount_residual", "amount_residual_currency",
                          "matched_debit_ids", "matched_credit_ids", "company_currency_id"])
    move = odoo / "addons/account/models/account_move.py"
    fields_present(move, ["origin_payment_id", "reversed_entry_id"])
    methods(move, {"_reverse_moves": ["self", "default_values_list", "cancel"]})
    fields_present(odoo / "addons/account/models/account_partial_reconcile.py",
                   ["debit_move_id", "credit_move_id", "debit_amount_currency",
                    "credit_amount_currency", "exchange_move_id", "company_currency_id"])
    methods(odoo / "odoo/addons/base/models/res_currency.py",
            {"_get_rates": ["self", "company", "date"]})
    account_dir = odoo / "addons/account"
    view = ET.parse(account_dir / "views/account_payment_view.xml")
    if not view.findall(".//*[@id='view_account_payment_form']"):
        raise ValueError("Native payment form XML ID missing.")
    if "account.action_report_payment_receipt" not in payment.read_text(encoding="utf-8"):
        raise ValueError("Native receipt action unavailable.")
    addons = [odoo / "odoo/addons", odoo / "addons", phone, merchant, ROOT]
    modules = ["matjari_vouchers"]
    if mode == "full":
        family = required_dir("FAMILY_DIR")
        for name, deps in (("matjari_family", []), ("matjari_family_commerce", ["matjari_family"]),
                           ("matjari_family_sale", ["matjari_family_commerce"]),
                           ("matjari_family_pos", ["matjari_family_sale", "point_of_sale"])):
            manifest(family / name, deps)
        methods(family / "matjari_family/models/family.py", {"_owned": ["self", "family_id"]})
        fields_present(family / "matjari_family_sale/models/sale_order.py", ["family_grant_id", "family_buyer_id"])
        addons.append(family)
        fields_present(odoo / "addons/point_of_sale/models/account_move.py", ["pos_order_ids"])
        fields_present(family / "matjari_family_pos/models/checkout.py", ["family_pos_grant_id", "family_pos_status", "family_pos_buyer_id"])
        modules += ["matjari_vouchers_family", "matjari_vouchers_business",
                    "matjari_vouchers_pos", "matjari_vouchers_family_pos"]
    if any(not p.is_dir() or "," in str(p) or "\n" in str(p) for p in addons):
        raise ValueError("Invalid addons path.")
    return odoo, addons, modules


def db_settings():
    name = os.environ.get("ODOO_DB", "")
    if not re.fullmatch(r"voucher_test[a-zA-Z0-9_]{1,48}", name):
        raise ValueError("Use a fresh disposable database named voucher_test*.")
    host = os.environ.get("PGHOST", "127.0.0.1")
    if host not in ("127.0.0.1", "localhost", "::1") and not host.startswith("/"):
        raise ValueError("Only a local PostgreSQL instance is supported by this runner.")
    port = int(os.environ.get("PGPORT", "5432"))
    if not 1 <= port <= 65535:
        raise ValueError("Invalid PostgreSQL port.")
    user = os.environ.get("PGUSER", getpass.getuser())
    password = os.environ.get("PGPASSWORD", "")
    for value in (host, user, password):
        if "\n" in value or "\r" in value:
            raise ValueError("Invalid database configuration.")
    return {"dbname": name, "host": host, "port": port, "user": user, "password": password}


def verify_empty_database(settings):
    import psycopg2
    with closing(psycopg2.connect(**settings, connect_timeout=5)) as conn:
        if conn.server_version < 160000:
            raise ValueError("PostgreSQL 16 or newer required.")
        with conn.cursor() as cur:
            cur.execute("""SELECT EXISTS (
                SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                 WHERE n.nspname NOT IN ('pg_catalog', 'information_schema')
                   AND n.nspname NOT LIKE 'pg_toast%'
                   AND c.relkind IN ('r','p','v','m','f','S')
            )""")
            if cur.fetchone()[0]:
                raise ValueError("Database is not empty. Refusing to install or update.")
        conn.rollback()


def source_revision(path):
    """Record commit and cleanliness locally; never print remote URLs or credentials."""
    try:
        revision = subprocess.check_output(
            ["git", "-C", str(path), "rev-parse", "HEAD"],
            stderr=subprocess.DEVNULL, text=True).strip()
        if not re.fullmatch(r"[0-9a-f]{40,64}", revision):
            return "unverified"
        dirty = subprocess.check_output(
            ["git", "-C", str(path), "status", "--porcelain", "--untracked-files=normal"],
            stderr=subprocess.DEVNULL, text=True)
        return revision + (" (dirty)" if dirty.strip() else " (clean)")
    except (OSError, subprocess.CalledProcessError):
        return "unverified"


def run(mode, preflight_only):
    odoo, addons, modules = validate_sources(mode)
    print("Source compatibility preflight passed (not an Odoo runtime test).", flush=True)
    for name in ("ODOO_DIR", "PHONE_DIR", "MERCHANT_DIR") + (("FAMILY_DIR",) if mode == "full" else ()):
        print(name + ": " + source_revision(required_dir(name)), flush=True)
    print("VOUCHERS: " + source_revision(ROOT), flush=True)
    print("Python: " + sys.version.split()[0], flush=True)
    if preflight_only:
        return 0
    settings = db_settings()
    verify_empty_database(settings)
    with tempfile.TemporaryDirectory(prefix="voucher-test-") as tmp:
        config = configparser.ConfigParser(interpolation=None)
        config["options"] = {
            "db_name": settings["dbname"], "db_host": settings["host"],
            "db_port": str(settings["port"]), "db_user": settings["user"],
            "db_password": settings["password"] or "False",
            "addons_path": ",".join(map(str, addons)),
            "data_dir": str(Path(tmp) / "data"), "list_db": "False",
            "http_interface": "127.0.0.1", "http_port": "0",
            "workers": "0", "max_cron_threads": "0", "without_demo": "all",
        }
        cfg = Path(tmp) / "odoo.conf"
        fd = os.open(cfg, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w") as stream:
            config.write(stream)
        args = [sys.executable, str(odoo / "odoo-bin"), "-c", str(cfg),
                "-d", settings["dbname"], "-i", ",".join(modules),
                "--test-enable", "--test-tags", ",".join("/" + m for m in modules),
                "--stop-after-init", "--no-http"]
        return subprocess.call(args, cwd=odoo)


if __name__ == "__main__":
    args = sys.argv[1:]
    if args not in (["core"], ["full"], ["core", "--preflight-only"], ["full", "--preflight-only"]):
        sys.exit("Usage: runtime_preflight.py core|full [--preflight-only]")
    try:
        sys.exit(run(args[0], len(args) == 2))
    except (OSError, ValueError, SyntaxError, ImportError) as exc:
        sys.exit("Preflight failed: " + str(exc))

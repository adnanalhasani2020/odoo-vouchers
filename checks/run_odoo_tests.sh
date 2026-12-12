#!/usr/bin/env bash
set -euo pipefail
# Trusted local checkout only; no secrets or external source downloads.
: "${ODOO_DIR:?Set ODOO_DIR to Odoo 20 checkout}"
: "${PHONE_DIR:?Set PHONE_DIR to compatible phone identity checkout}"
: "${MERCHANT_DIR:?Set MERCHANT_DIR to compatible merchant account checkout}"
: "${ODOO_DB:?Set ODOO_DB to a fresh disposable PostgreSQL database}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PYTHON="${PYTHON:-python3}"
exec "$PYTHON" "$ODOO_DIR/odoo-bin" \
  --addons-path="$ODOO_DIR/odoo/addons,$ODOO_DIR/addons,$PHONE_DIR,$MERCHANT_DIR,$ROOT" \
  -d "$ODOO_DB" -i matjari_vouchers --test-enable --test-tags /matjari_vouchers \
  --stop-after-init --workers=0 --max-cron-threads=0 "$@"

#!/usr/bin/env bash
set -euo pipefail
# Trusted local checkout only; no secrets or external source downloads.
: "${ODOO_DIR:?Set ODOO_DIR to Odoo 20 checkout}"
: "${PHONE_DIR:?Set PHONE_DIR to compatible phone identity checkout}"
: "${MERCHANT_DIR:?Set MERCHANT_DIR to compatible merchant account checkout}"
: "${ODOO_DB:?Set ODOO_DB to a fresh disposable PostgreSQL database}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PYTHON="${PYTHON:-python3}"
MODE="${1:-core}"
if [[ "$MODE" == core || "$MODE" == full ]]; then shift || true; else echo "Use core or full"; exit 2; fi
if [[ "$ODOO_DB" != voucher_test* ]]; then
  echo "Safety: use a disposable database named voucher_test*." >&2; exit 2
fi
ADDONS="$ODOO_DIR/odoo/addons,$ODOO_DIR/addons,$PHONE_DIR,$MERCHANT_DIR,$ROOT"
MODULES=matjari_vouchers
TAGS=/matjari_vouchers
if [[ "$MODE" == full ]]; then
  : "${FAMILY_DIR:?Set FAMILY_DIR to compatible family checkout}"
  ADDONS="$ADDONS,$FAMILY_DIR"
  MODULES="$MODULES,matjari_vouchers_family,matjari_vouchers_business"
  TAGS="$TAGS,/matjari_vouchers_family,/matjari_vouchers_business"
fi
exec "$PYTHON" "$ODOO_DIR/odoo-bin" \
  --addons-path="$ADDONS" -d "$ODOO_DB" -i "$MODULES" \
  --test-enable --test-tags "$TAGS" --stop-after-init --workers=0 --max-cron-threads=0 "$@"

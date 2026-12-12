# Matjari Vouchers | السندات

Independent Odoo 20.0 addon. Depends on the existing `matjari_merchant_accounts` and native `account`. Install the merchant runtime candidate (or a later compatible merged release), and its phone identity dependency. Add all addon repositories to addons_path.

The workflow supports two parties, receipt/disbursement requests (from merchant perspective), counteroffers, consent, rejection, withdrawal, audit history, retry keys and exact matching to an existing native posted payment. No duplicated ledger, balance, identity or family model. Approval does not post money. A merchant accountant must independently verify the money and use Odoo's native payment workflow. A separate link action associates the existing payment. No automatic posting, bank transfer, invoice allocation or reversal.

Development only. Do not use for live money until Odoo installation, role, multi-company, race and accounting lifecycle tests pass. API contract: docs/api.md. Static checks: python3 checks/check_addon.py.

Optional generic alerts use the merchant account notification opt-in and Odoo mail, not a new notification service. Runtime tests are included in matjari_vouchers/tests; run the addon test tag on an isolated, configured Odoo database with compatible dependencies. Static CI alone does not establish runtime readiness.

Proof images are private, limited JPEG/PNG attachments with revision history and an authorized API. No public attachment token or payment verification claim.

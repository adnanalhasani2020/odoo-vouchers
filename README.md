# Matjari Vouchers | السندات

Independent Odoo 20.0 addon. Depends on the existing `matjari_merchant_accounts` and native `account`. Install the merchant runtime candidate (or a later compatible merged release), and its phone identity dependency. Add all addon repositories to addons_path.

The workflow supports two parties, receipt/disbursement requests (from merchant perspective), counteroffers, consent, rejection, withdrawal, audit history, retry keys and exact matching to an existing native posted payment. No duplicated ledger, balance, identity or family model. Approval does not post money. A merchant accountant must independently verify the money and use Odoo's native payment workflow. A separate link action associates the existing payment, or the accountant can explicitly confirm native posting after checking candidates. Explicit accountant-controlled native posting is available as a development path; no automatic posting on acceptance, bank transfer, invoice allocation or reversal.

Development only. Do not use for live money until Odoo installation, role, multi-company, race and accounting lifecycle tests pass. API contract: docs/api.md. Static checks: python3 checks/check_addon.py.

Optional generic alerts use the merchant account notification opt-in and Odoo mail, not a new notification service. Runtime tests are included in matjari_vouchers/tests; run the addon test tag on an isolated, configured Odoo database with compatible dependencies. Static CI alone does not establish runtime readiness.

Proof images are private, limited JPEG/PNG attachments with revision history and an authorized API. No public attachment token or payment verification claim.

Bilateral cancellation requires the other party's agreement. Unlinked requests can be closed without a financial effect. Linked requests require native Odoo cancellation and verification before the voucher is marked cancelled. No reversal on consent alone. See docs/posting.md.

Native posting is off by default; the Settings administrator can enable it per company only after tests. Use checks/run_odoo_tests.sh with trusted Odoo, identity and merchant checkouts and a fresh test database. See docs/posting.md.

Validated native reversal linking, restricted cash-only native reversal and linked replacement requests: docs/correction.md. Authenticated mobile-friendly web inbox and PDF request record: /vouchers. No direct model ACLs or public proof URLs. The UI is a first-pass web interface, not a complete accounting workspace. Native runtime and PDF rendering still require tests.

Scoped reviewer roles, activity reports, native invoice reconciliation and web accounting workspace: docs/settlement.md. No extra ledger. Simple company-currency receipts only for direct settlement; finance writes remain off by default. Web proof upload and accounting forms are implemented but untested on a running server.

Single-step accountant approval is implemented: approve and create native account.payment (including native action_post), or approve and link an existing payment, atomically. No duplicate payment model. See docs/posting.md. The company pilot gate still defaults off and runtime tests remain required.

# Matjari Vouchers | السندات

Independent Odoo 20.0 addon. Depends on the existing `matjari_merchant_accounts` and native `account`. Install the merchant runtime candidate (or a later compatible merged release), and its phone identity dependency. Add all addon repositories to addons_path.

The workflow supports two parties, receipt/disbursement requests, counteroffers, rejection, withdrawal, audit history and native accounting approval. Merchant approval creates and posts an original account.payment or links a verified existing native payment in the same transaction. A request is never marked accepted without a native payment link. Customer confirmation of merchant proposals is a separate awaiting-accounting state. No duplicate ledger, identity or balances; no bank transmission.

Development only. Do not use for live money until Odoo installation, role, multi-company, race and accounting lifecycle tests pass. API contract: docs/api.md. Static checks: python3 checks/check_addon.py.

Optional generic alerts use the merchant account notification opt-in and Odoo mail, not a new notification service. Runtime tests are included in matjari_vouchers/tests; run the addon test tag on an isolated, configured Odoo database with compatible dependencies. Static CI alone does not establish runtime readiness.

Proof images are private, limited JPEG/PNG attachments with revision history and an authorized API. No public attachment token or payment verification claim.

Bilateral cancellation requires the other party's agreement. Unlinked requests can be closed without a financial effect. Linked requests require native Odoo cancellation and verification before the voucher is marked cancelled. No reversal on consent alone. See docs/posting.md.

Native posting is off by default; the Settings administrator can enable it per company only after tests. Use checks/run_odoo_tests.sh with trusted Odoo, identity and merchant checkouts and a fresh test database. See docs/posting.md.

Validated native reversal linking, restricted cash-only native reversal and linked replacement requests: docs/correction.md. Authenticated mobile-friendly web inbox and PDF request record: /vouchers. No direct model ACLs or public proof URLs. The UI is a first-pass web interface, not a complete accounting workspace. Native runtime and PDF rendering still require tests.

Scoped reviewer roles, activity reports, native invoice reconciliation and web accounting workspace: docs/settlement.md. No extra ledger. Simple company-currency receipts only for direct settlement; finance writes remain off by default. Web proof upload and accounting forms are implemented but untested on a running server.

Single-step accountant approval is the only financial approval path: approve and create native account.payment (including native action_post), or approve and link an existing payment, atomically. No duplicate payment model. See docs/posting.md. The company pilot gate still defaults off and runtime tests remain required.

Version 20.0.1.3.0 removes previous separate posting/link routes and consent-only merchant approval; an upgrade migration retains historical requests without payment as awaiting accounting. Runtime migration testing is still required.

Optional family-sale integration: install matjari_vouchers_family to read owner-authorized native invoice allocations for family purchases. No spending grant becomes payment authority. See docs/family.md. Activity reports can be exported as Excel-compatible UTF-8 CSV (request totals, not ledger totals). Runtime: checks/run_odoo_tests.sh core or full with trusted checkouts and voucher_test* disposable database.

Optional bilateral business module matjari_vouchers_business shares native payment matching/creation with the base voucher addon. Two authorized accountants record their own companies' native payments; no cross-company accounting writes or duplicate ledger. Same-database, same-currency pilot with reciprocal company allowlists. See docs/business.md for limitations and runtime tests.

Business vouchers now support counterproposals, bilateral cancellation resolution via original native cancellations/reversals, and independent native customer invoice/vendor bill reconciliation. See docs/business.md. No direct payment cancellation from the adapter; no second accounting engine.

Business voucher web inbox: /vouchers/business. Supports private image evidence using the common validator, opt-in generic Odoo notifications, native receipt report, activity report and Excel-compatible CSV. See docs/business.md; actual HTTP and mail delivery remain untested.

Ordered batch settlement for up to twenty own invoices or bills, with shared preview/confirmation UI and atomic rollback, reuses native Odoo reconciliation. See docs/settlement.md.

Runtime readiness: see docs/runtime.md. The local test runner checks Odoo 20 dependency interfaces and rejects nonempty databases; core/full source-only preflight is available. Approval and replacement retries return the existing result for an exact previously successful request instead of duplicating payments. Actual Odoo/PostgreSQL validation is still pending.

Optional voucher reminders use native Odoo cron and mail, disabled by default. One generic notice after 48 hours per actionable revision, for both customer and business requests. See docs/reminders.md.

Optional POS integrations matjari_vouchers_pos and matjari_vouchers_family_pos classify and settle native single-order credit invoices, reuse original account payments and family ownership, and never add POS payments. See docs/pos.md.

Opt-in foreign-currency vouchers and same-currency invoice allocations now use native Odoo currency rates and exchange differences, with exact foreign-currency residual validation. Different invoice/payment currencies and companies with different base currencies remain outside this pilot.

Limited cross-currency native preview/confirmation is now available for unmatched invoice/payment pairs with one company-currency side. Both amounts are shown, then verified after native reconciliation. Business companies may have different base currencies when both opt in. Runtime validation remains pending.

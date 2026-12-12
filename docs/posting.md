# Unified native financial approval

All routes authenticated JSON-RPC POST under /vouchers/v1. Merchant approval requires existing company authorization and native accounting administrator rights. Native accounting runs as the actual accountant with only the selected company. New posting remains off by default; enable per company only after Odoo runtime tests.

- approval/options: voucher_id, company_id. For a pending customer proposal or confirmed request awaiting accounting, lists eligible manual native method lines, matching journal type and effective currency, and possible existing non-canceled/non-rejected payments for the same contact/direction/currency/date/amount (including drafts and already-linked payments). A truncated search blocks new creation.
- approval/confirm: voucher_id, revision, company_id, confirmed=true, exactly one of method_line_id (create and post original account.payment) or payment_id (link existing original posted payment). The accountant independently verifies actual payment. Both consent and accounting succeed together or roll back inside a savepoint. The final state accepted requires native payment_id via database constraint. No money transmission, invoice allocation or separate accounting ledger.
- Existing native payment linking checks exact company, contact, direction, currency, amount, date, posted move and receivable ownership; one payment per request and one request per payment. Cash/bank match journal type. Bank references must match when linking. No external settlement verification.
- New posting requires eligible configured journal and payment account. Bank payment requires reference. Possible duplicate records or repeated reference block creation; unrelated native Odoo writers are outside the request lock.
- /decide accept is customer-only, setting confirmed for a merchant proposal. Merchant cannot accept without recording. Reviewer can reject or counter but not approve financially. Removed legacy /post/options, /post/candidates, /post/confirm and /link_payment routes and duplicate posting form. Use approval endpoints for new and existing native payments.
- cancel/request: voucher_id, revision, reason, optional company_id. Either party can request cancellation of confirmed or accepted request; blocks approval while pending.
- cancel/decide: voucher_id, revision, accept boolean, reason (required on rejection), optional company_id. Opposite party only. Unlinked agreement closes request; linked agreement awaits native cancellation or reversal.
- cancel/withdraw: voucher_id, revision, optional company_id. Requesting side only for pending cancellation.
- cancel/resolve: voucher_id, revision, company_id, reason. Accountant verifies canceled native payment and retained canceled move; reversal uses correction.md. Never delete financial history.

Upgrade 20.0.1.3.0 migrates legacy accepted rows without payment_id to confirmed, preserving request history and revision. No historical payment creation or deletion. The migration and constraint require runtime upgrade testing.

Original native payment number is displayed for valid linked/canceled/reversed payment. Authorized accountant can open original Odoo Customer Payments form from voucher detail; original form has a scoped Voucher request smart button. No core edits. Native Odoo access and active company selection apply.

The accountant may download the original Odoo payment receipt directly from voucher detail, using account.action_report_payment_receipt under native accounting access. This is distinct from the request record PDF and is unavailable for canceled/reversed/invalid links. The native report renderer requires runtime testing.

Exact successful approval retries (same authenticated accountant, original input revision and original method or existing payment ID) return the already linked native payment without writing another payment or incrementing revision. Different or stale inputs fail. Existing records created before this release lack the replay metadata and require a detail refresh. Matching also checks the native origin_payment_id, entry date, exact signed counterpart amount in payment currency and bank reference.

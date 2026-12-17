# Voucher API v1 — development contract

All endpoints are authenticated JSON-RPC POST, rooted at /vouchers/v1. Omit company_id for customer side; explicit company_id requires existing merchant company authorization and either designated voucher reviewer or native accounting administrator. Financial approval requires native accounting administrator. Customer identity comes only from authenticated session and existing verified relationship. No direct ORM model ACLs are granted. Never expose private service methods via generic RPC. Company is the initial merchant identity within one database. Do not infer family delegation or inter-company settlement.

* submit: account_id, request_key (stable client-generated 16–80 ASCII letters/digits/underscore/hyphen), kind receipt/disbursement, currency_id (active native currency), amount (positive decimal string within 12 whole and 6 fractional digits, exact currency rounding), payment_date YYYY-MM-DD (not future), method cash/bank/other, optional reference (120 chars), note (1000 chars), company_id.
* list: optional company_id, account_id, state, before_id; up to 50 rows with cursor.
* detail: voucher_id, optional company_id.
* history: voucher_id, optional company_id, before_id; audit snapshots and side, not staff identity.
* decide: voucher_id, revision, action accept/reject/counter/withdraw, optional company_id, reason, proposal. Counter requires all six fields currency_id, amount, payment_date, method, reference, note; kind cannot change. Only the opposite side may reject/counter; accept is customer-only for a merchant proposal and sets confirmed (awaiting accounting). Merchant acceptance must use approval/confirm. Initiating side can withdraw pending request. Reject/counter require reason. New proposal switches reviewing side. Each mutation increments revision. Refresh on stale revision.
* approval/options and approval/confirm: the sole financial approval API. See posting.md for parameters and native payment matching.

Accepted means approved and linked to an original Odoo payment; confirmed means awaiting accounting, not approved. Payment status is independently computed: unlinked, linked, cancelled, reversed or needs_review. No automatic reconciliation or bank transfer. Accountant must independently verify money. Native cancel/change can invalidate link; history remains. Historical reads remain available to the parties with current role/identity authorization. Shared/parent/child contacts are rejected on initial submission. No legacy linked contacts yet.

Idempotent submit compares normalized initial payload; retry with same key and different data rejected. Relationship row serializes changes and submission; database unique constraints are authoritative. A stale mutation must refresh and not be blindly repeated. Real PostgreSQL concurrency and Odoo retry behavior require testing. No direct database access for clients. No customer-triggered accounting posting, family access or merchant-to-merchant transfer yet.

* currencies: account_id, optional company_id. Lists active native currency IDs, codes and rounding, plus company currency; active relationship required.
* Notifications reuse the existing merchant notification opt-in; native Odoo mail sends generic alerts only to the opposite side (appointed accounting managers or customer). Actual delivery depends on mail configuration. No amount, reference or identity in alert body.
* Contact validity is rechecked before accept/counter/link, including archived users sharing the same contact. Linking requires active verified relationship; suspended or closed accounts cannot add links. Accountant search is restricted to the authorized company.

* proof/add: voucher_id, revision, data (strict Base64, no data URL), optional company_id. Only current proposing side before review; increments revision, adds audit event. Three unique immutable JPEG/PNG images per request, at most 2 MiB each, single frame and max 12 megapixels. Original bytes retained, not a bank confirmation; SHA-256 is integrity metadata only. Older images remain after a counteroffer; review their side and added revision before approving. Client must render as an image, never HTML. Do not log payloads.
* proof/list: voucher_id, optional company_id. Returns metadata only (side, revision, size, MIME, digest, date).
* proof/content: voucher_id, proof_id, optional company_id. Returns matching metadata and Base64 content only to authorized parties. No direct binary URL or public attachment token. No raw model ACLs. Storage quotas beyond per-request limits, retention and runtime authorization tests remain production gates.

Native accountant posting and bilateral cancellation: see [posting.md](posting.md). State filter also accepts confirmed and cancelled.

Inbox filters: list accepts optional kind (receipt/disbursement), direction (incoming/outgoing relative to original sender), cancellation_state, query (reference substring up to 120 characters). Each row marks whether current side owes a proposal or cancellation decision. counts accepts company_id/account_id and returns counts by request state, total, pending-review counts and awaiting_accounting. No accounting totals or balance duplication.

Correction, reversal, web inbox and PDF: see [correction.md](correction.md). Payment status also includes reversed and needs_review for unlinked native reversals. The request report is not a native payment receipt.

Optional same-database business-to-business vouchers use /vouchers/v1/business/*, see [business.md](business.md). Customer vouchers retain the unified approval contract. No cross-company access or company identity inferred from personal accounts.

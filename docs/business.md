# Optional business-to-business voucher adapter (development)

Install matjari_vouchers_business alongside matjari_vouchers. In each company's Settings, authorize the counterpart company in Business voucher counterparties; both sides must allow each other. Both must use one currency, shared active distinct company contacts and configured native accounting. These are actual res.company/res.partner records, not personal merchant owners, new identities or a new ledger. No arbitrary company discovery. Only existing appointed merchant accountants with native accounting manager rights and allowed company membership access these endpoints.

Example: A sends a request saying it paid B. B independently verifies money and approves, creating or linking a native customer inbound account.payment in B, with A's actual company contact and receivable. Request becomes recipient_recorded. A independently verifies and records native supplier outbound account.payment in A, with B's contact and payable. Then request is accepted. For a request to receive money, the roles are reversed. No bank transmission and no financial write in the other company. The same actor cannot approve both stages. Current proposing company cannot bypass the other company's approval. Before any payment, the reviewing company may counter with corrected details; recording order follows the current proposer. Each side's operation is atomic in its own transaction; the pair is NOT a distributed atomic transaction.

Routes authenticated JSON-RPC POST under /vouchers/v1/business:
- counterparties: company_id. Reciprocal configured companies only.
- submit: company_id, counterparty_id, direction (pay/receive from issuer's perspective), request_key, currency_id, amount decimal string, payment_date, method, optional reference/note. Validated by existing voucher validator. Bank requires reference. Retry key scoped to issuer company and original actor; conflicting payload fails.
- list: company_id, optional before_id/state. Cursor 50. States pending, recipient_recorded, accepted, rejected, withdrawn, cancelled.
- detail: company_id, request_id. Shows shared request and own native payment ID/number; other company exposes only accounting status, never native record ID, journal or account details. Changes/reversals in native accounting are detected as needs_review.
- history: company_id, request_id, optional before_id. Audit action, company, state, reason and revision; not staff identities.
- decide: company_id, request_id, revision, action reject/withdraw, optional reason. Current reviewing company may reject with reason; original issuer may withdraw only before any accounting record.
- approval/options: company_id, request_id. Only the current authorized recording side; returns eligible native journals and existing candidates.
- approval/confirm: company_id, request_id, revision, confirmed=true, exactly one of method_line_id or payment_id. Uses the existing native payment matching and creation service. New posting requires company pilot flag. Never creates another payment when linking. Checks shared claims with base voucher addon; each native business payment has a unique link. Locks request and company-pair version rows; duplicate checks remain conservative and do not cover unrelated external native writers.

No direct model ACLs. No cross-company native sudo for payments. No automatic accounting cancellation, refund, FX, inter-database routing or payment initiation. A recorded mismatch is visible as needs_review and requires native accounting review. No public production use before runtime tests, multi-company record rules, contact mapping, lock behavior, configuration revocation and reconciliation validation. Base and business model links are distinct by company-contact vs individual-contact policy; cross-model link checks also apply. Full test mode installs this optional module alongside the family integration.

## Corrections and cancellation

- counter: company_id, request_id, revision, amount, payment_date, method, reference, note, reason. Only the current reviewing company, before either native payment. Same parties, direction and currency. New proposal switches reviewing side and retains audit snapshots. Original retry payload remains immutable.
- cancel/request: company_id, request_id, revision, reason. Either party for partially or fully recorded requests.
- cancel/decide: company_id, request_id, revision, accept boolean, reason (required on rejection). Other company and distinct actor only.
- cancel/withdraw: company_id, request_id, revision. Requesting company only while pending.
- cancel/resolve: company_id, request_id, revision, reason, optional reversal_id. Own recorded native payment only. Perform cancellation or reversal using Odoo first. Verifies retained canceled entry or exact posted native reversal using the shared reversal matcher. Other company must resolve its own payment separately if recorded. The request becomes cancelled only once every existing native payment is resolved. Does not itself initiate money movement, cancel or reverse a native record. Original payment links remain retained.

## Settlement

Both native payments must be valid, both companies still authorized, no unresolved cancellation. Only simple same-currency one-line receivable/payable entries and eligible posted invoices/bills; no cash-basis tax, multi-installment, foreign-currency or arbitrary write-off. Each side independently selects and reconciles its own document. Reuses base native reconciliation engine with customer vs supplier signs. The other side never receives invoice IDs or allocation amounts.

- settlement/options: company_id, request_id, optional before_id. Eligible own posted sales invoices or vendor bills with residuals.
- settlement/confirm: company_id, request_id, revision, invoice_id, confirmed=true, expected_amount decimal string. Revalidates residuals under lock and reconciles exact minimum available via native Odoo.
- settlement/history: company_id, request_id. Current own authorized invoice allocations and remaining amount.

Runtime tests cover counterproposal, independent cancellation and vendor/customer reconciliation. Real Odoo installation and testing remain mandatory.

## Mobile web, evidence and reports

Open /vouchers/business to select an authorized company. The mobile-friendly pages use the existing voucher layout and service methods; create, approve and record/link, counter, reject, withdraw, cancellation, native correction resolution, settlement and proof upload use authenticated CSRF-protected forms with revision checks. The own native receipt uses account.action_report_payment_receipt and current actor's native payment access. No other company's payment ID or PDF is provided. Historical or revoked scopes may remain readable under current company authorization; new posting requires reciprocal authorization.

Evidence routes under /vouchers/v1/business:
- proof/add: company_id, request_id, revision, data (strict Base64). Current proposing company only while pending, reciprocal authorization. Shared validator: JPEG/PNG, max 2 MiB, 12 MP, one frame. At most three immutable images, unique SHA-256 per request. Added revision retained after counterproposal.
- proof/list: company_id, request_id.
- proof/content: company_id, request_id, proof_id. Scoped to both participating companies; no raw ORM ACL/public token. Native image bytes are retained and deliberately shared with counterparty, not independently verified payment proof.

Generic alerts reuse the existing merchant opt-in matjari_notify_accounts and native Odoo mail. Only active appointed accounting managers of the opposite company are notified, no amounts/references in mail. No notifications on private invoice allocation. Actual delivery depends on server mail configuration. No external messaging provider or scheduled reminder yet.

- report: company_id, start_date, end_date, optional counterparty_id. Max 367 inclusive days, scoped aggregates by counterparty, currency, direction and current request state, not actual cash flow or balances.
- /vouchers/business/report and /vouchers/business/report/csv: web report and UTF-8 CSV with formula-prefix protection. No native ledger duplicated.

Runtime HTTP rendering, report rendering, notifications, proof authorization, multi-company accounting and real PostgreSQL tests remain required. Initial web interface uses English labels, ready for later translations. No APK or WhatsApp integration in this revision.

### Batch settlement
The business settlement/batch/preview and settlement/batch/confirm endpoints use the same native batch engine described in settlement.md, with company_id and request_id rather than voucher_id. Each side can settle up to 20 own eligible invoices or bills in the order supplied. Shared web selection and preview use the same engine. No invoice IDs or amounts enter shared audit events.

Exact successful approval retries are supported per company side, using the original authorized accountant, source revision and target. A successful retry returns the current request summary without another accounting write. Existing older sides without replay metadata require a detail refresh.

Foreign-currency pilot: the two companies must still use the same base accounting currency; a shared active foreign transaction currency is available only when both enable the foreign-currency voucher setting. Each company records and reconciles independently with its own native journals and exchange-rate configuration. A single request has one shared currency; cross-currency invoices and different base currencies are not supported by this pilot. Existing web create form now offers currency selection when opted in.

Companies may now have different accounting base currencies provided both enable foreign-currency vouchers for the common transaction currency. Each company's existing journal/rate checks and native accounting remain independent. The limited single-invoice cross-currency preview/confirmation is shared with customer vouchers. No shared exchange rates or accounting entries. See settlement.md; this is an unvalidated runtime pilot.

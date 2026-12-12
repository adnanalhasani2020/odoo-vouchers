# Settlement, reviewer roles and activity reports

## Authorization
An existing merchant company manager with native accounting administrator rights retains all previous operations. The Settings administrator may additionally assign existing merchant managers as voucher reviewers through the company form. A reviewer must still pass the original merchant manager and company checks. Reviewers may create, reject, counter, request/decide cancellation, view scoped requests/proofs/allocations and reports. They cannot approve financially, post, link payment, resolve native cancellation, reverse, or settle invoices. No new direct model ACLs. Native accounting operations continue under actual accountant identity with one allowed company. Revoking original merchant appointment also revokes reviewer access.

## Settlement API
All POST JSON-RPC /vouchers/v1:
- settlement/options: voucher_id, company_id, optional before_id. Only accountant, accepted linked receipt, active relationship, exact individual contact, no unresolved cancellation. Lists eligible posted customer invoices and suggested allocation, with cursor and suggested_amount_text for explicit confirmation.
- settlement/confirm: voucher_id, revision, company_id, invoice_id, confirmed=true, expected_amount (positive decimal string from the options result). Company pilot flag must be on. Native reconcile of one payment receivable line and one invoice receivable line, same account, company, contact and company currency. Allocates minimum current open residual; partial invoice settlement or remaining customer credit is possible. No write-off, arbitrary allocation, supplier document, refund, foreign currency, installments, cash-basis taxes, or automatic bank reconciliation. Lock and revalidate native lines; reject a changed expected allocation before reconciling; verify created partial matches the chosen lines and expected value. Never create another payment.
- settlement/history: voucher_id, optional company_id. Current native direct invoice/credit-note allocations by payment currency, unallocated amount and flag for omitted other matches. Not an immutable historical report. Exact company/contact ownership enforced; no other matches or internal account details exposed.

## Reports and UI
- report: start_date, end_date, optional company_id/account_id. ISO dates, max 367 inclusive days, grouped by native currency, kind and current request state. Amounts are requested amounts, not posted accounting balance, cash flow or revenue. No cross-currency sum.
- /vouchers/report: date-filtered report.
- /vouchers/view/<id>/finance: accountant workspace for invoice allocation forms. Financial approval, including native candidates and posting, is exclusively on the voucher review page. Every accounting write uses CSRF, explicit confirmation and service authorization.
- Request detail displays current allocations and scoped proof upload/download. Native reversal/cancellation resolution and complex settlement remain native Odoo or authorized API operations.

Runtime tests included, not yet executed on an Odoo server. Before production validate access, HTTP forms, concurrency, native reconciliation, cash basis/FX exclusions and actual role configuration.

Activity report CSV: authenticated GET /vouchers/report/csv with start_date/end_date and optional company_id. Uses same report authorization and aggregates; Excel-compatible UTF-8 BOM, no free-text notes or customer names. Not a ledger export.

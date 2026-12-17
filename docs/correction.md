# Correction, reversal and web interface

All JSON-RPC routes below are authenticated POST under /vouchers/v1.

- reversal/link: voucher_id, revision, company_id, reversal_id, reason. Accountant only, after bilateral cancellation agreement. Links an existing exact native posted reversal of the original posted entry. Same company and journal, equal opposite line balances and currency amounts per account/contact/currency, no other active reversal or reversal of reversal. Original payment remains historical. No inference of bank refund.
- reversal/create: voucher_id, revision, company_id, confirmed=true, reason. Disabled with the company posting pilot flag. Only uncomplicated, unreconciled, two-line cash payments in company currency, no invoice/bank matches or prior active reversals. Uses native Odoo _reverse_moves(cancel=True), native accounting access and lock-date rules; requires actual posted reversal today. No bank transfer or physical cash movement is executed. For other cases use native Odoo correction and link the result.
- replace: voucher_id, revision, request_key, currency_id, amount, payment_date, method, optional reference/note/company_id. Both sides may initiate a fresh request after resolved cancellation with valid accounting status. One replacement per original, same kind and relationship. New request requires new consent, no inherited payment link. Refresh original after any stale revision; do not reuse unrelated retry keys.

The linked reversal is revalidated on read; later changes, further reversals or mismatches produce needs_review. Existing native accounting writers are not serialized by the voucher lock; concurrency tests are a release gate. No automatic invoice reconciliation or replacement posting.

Web: /vouchers opens customer or authorized merchant scope, /vouchers/inbox lists scoped requests, filters and pending counts; /vouchers/view/<id> displays details, proof metadata and recent history. POST decisions use CSRF protection and original revision checks. Creation and counterproposal are also available through scoped CSRF-protected web forms. Proof upload/download is scoped. Unified financial approval is on the review page; reversal resolution uses native accounting or the authorized API. No direct ORM model access.

PDF: /vouchers/view/<id>/pdf (optional company_id for accountant) generates a non-cached request record through Odoo QWeb. The report model also independently authorizes generic report rendering. It is not an official native payment receipt or bank proof. PDF renderer and actual QWeb/HTTP authorization must be tested on a real server. No attachments saved or public proof tokens.

Exact retries of replacement creation return the same replacement when the original input revision, origin side, request key and normalized original payload match. Legacy replacements without source revision metadata require a detail refresh. Different replacement requests remain blocked.

# Optional family-sale integration

Install matjari_vouchers_family only when matjari_vouchers and matjari_family_sale are installed. The base voucher addon remains independent of Family.

POST JSON-RPC /vouchers/v1/family/allocations, voucher_id, family_id: verified family owner only, must also be the authorized customer of the voucher. Returns current native reconciliation allocations attributable to posted customer invoices whose commercial lines all refer to confirmed native orders of that one family. Exact merchant, contact, sponsor and currency are checked. Mixed personal/family invoices, mixed families, credit notes and ambiguous native order lineage are excluded. No other family details, payment balance or unrelated allocations returned. This is not an immutable history; native reconciliation changes are reflected on read.

Family purchase permission is not financial authority. Members cannot approve, create or see another person's voucher by virtue of a spending grant. No new payments, ledger, family spending restoration, or budget changes. Payments settle receivables; they do not restore spending caps. Family's own native credit-note workflow remains authoritative. Optional POS family attribution is outside this initial Sale adapter.

Runtime tests require the compatible family repository as an additional addons_path. Existing native invoice settlement works for the sponsor without this module; the adapter is for family-specific visibility only.

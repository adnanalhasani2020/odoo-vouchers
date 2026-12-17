# Optional POS voucher integration

Install matjari_vouchers_pos with native point_of_sale. For delegated family POS checkout, additionally install matjari_vouchers_family_pos with existing family sale/POS addons. Both are optional and no native POS models are replaced.

The adapter recognizes one native posted customer invoice belonging to exactly one completed positive POS order, with the same customer, company and currency, no reversal/refund and exactly one positive native pay_later payment equal to the original invoice total. The existing receipt approval and invoice reconciliation services remain authoritative. No POS payment is added by voucher settlement; no order, session, stock, cap or ledger is changed by this adapter. Existing cash/card/mixed or grouped POS invoices stay in native accounting rather than the simplified voucher allocation workflow. Native invoice residuals determine the amount available to settle; a pay_later POS order state paid/done does not itself mean cash was received.

POST /vouchers/v1/pos/allocations: voucher_id, optional company_id. Returns current native allocations associated with eligible credit POS orders, including invoice ID, amount, POS order ID/reference, currency and status. Customer must own voucher; merchant must be authorized accountant with native payment/invoice visibility. Other allocations excluded. Not a second accounting statement.

Family owner sees committed family POS allocations via existing /vouchers/v1/family/allocations, source=pos vs sale. Same grant/owner/buyer/merchant lineage checked; no family member gets authority to approve another person's payment. Paying a debt does not restore family purchase caps. No offline checkout, POS refund handling or custom payment initiation is introduced here; existing experimental family POS checkout is independently subject to its own runtime gates.

Full runtime test mode includes both optional POS addons; native POS fixtures require installation and actual Odoo tests before use. Ordinary non-POS vouchers remain independent.

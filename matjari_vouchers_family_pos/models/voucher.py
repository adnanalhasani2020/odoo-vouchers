from odoo import models


class VoucherFamilyPOS(models.Model):
    _inherit = "matjari.voucher.request"

    def _family_invoice_attribution(self, voucher, invoice):
        if not invoice or not invoice.pos_order_ids:
            return super()._family_invoice_attribution(voucher, invoice)
        # Do not fall through to Sale attribution for a mixed invoice.
        if invoice.invoice_line_ids.sale_line_ids:
            return None
        order = self._pos_credit_order(voucher, invoice)
        if not order or order.family_pos_status != "committed":
            return None
        grant = order.family_pos_grant_id
        family = grant.member_id.family_id
        if (not grant or not family or family.owner_id != voucher.customer_id
                or family.owner_id.partner_id != voucher.partner_snapshot_id
                or grant.company_id != voucher.company_id
                or grant.scope_id.sponsor_id != voucher.customer_id
                or order.family_pos_buyer_id != grant.member_id.user_id):
            return None
        return {"family_id": family.id, "source": "pos",
                "orders": [{"id": order.id, "reference": order.pos_reference or order.name}]}

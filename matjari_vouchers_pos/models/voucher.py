from odoo import api, models, _
from odoo.exceptions import AccessError


class VoucherPOS(models.Model):
    _inherit = "matjari.voucher.request"

    def _pos_credit_order(self, voucher, invoice):
        """Read exact native order lineage only after invoice scope is established.

        POS cash/card/mixed payments, grouped invoices and refunds stay in
        native accounting. A pay_later POS payment is not a cash receipt.
        """
        if (not invoice or invoice.state != "posted" or invoice.move_type != "out_invoice"
                or invoice.company_id != voucher.company_id
                or invoice.partner_id != voucher.partner_snapshot_id
                or invoice.currency_id != voucher.currency_id):
            return self.env["pos.order"].sudo().browse()
        orders = invoice.sudo().with_context({}).pos_order_ids
        if len(orders) != 1:
            return orders.browse()
        order = orders
        currency = voucher.currency_id
        if (order.account_move != invoice or order.state not in ("paid", "done")
                or order.company_id != voucher.company_id
                or order.partner_id != voucher.partner_snapshot_id
                or order.currency_id != currency or order.is_refund or order.refunded_order_id
                or order.amount_total <= 0 or currency.compare_amounts(order.amount_total, invoice.amount_total)
                or invoice.reversal_move_ids.filtered(lambda m: m.state != "cancel")
                or len(order.payment_ids) != 1):
            return orders.browse()
        payment = order.payment_ids
        if (payment.payment_method_id.type != "pay_later" or payment.amount <= 0
                or currency.compare_amounts(payment.amount, order.amount_total)):
            return orders.browse()
        return order

    def _eligible_invoice_line(self, voucher, payment_line, invoice, cross_currency=False):
        target = super()._eligible_invoice_line(voucher, payment_line, invoice, cross_currency=cross_currency)
        if not target:
            return target
        # Native non-POS invoices follow existing rules; do not alter POS
        # checkout, payment, sync, session closing or native reconciliation.
        if invoice.sudo().with_context({}).pos_order_ids and not self._pos_credit_order(voucher, invoice.sudo().with_context({})):
            return payment_line.browse()
        return target

    @api.model
    def _pos_allocations(self, voucher_id, company_id=None):
        side, voucher = self._get(voucher_id, company_id)
        if voucher.kind != "receipt":
            return {"rows": [], "status": voucher._payment_status(), "currency_id": voucher.currency_id.id}
        if side == "merchant":
            self._require_finance()
            env = self._native_env(voucher)
            if voucher.payment_id and not env["account.payment"].search([
                    ("id", "=", voucher.payment_id.id), ("company_id", "=", voucher.company_id.id)], limit=1):
                raise AccessError(_("Native payment unavailable."))
        history = self._settlement_history(voucher_id, company_id)
        ids = [item["invoice_id"] for item in history["rows"]]
        if side == "merchant":
            ids = env["account.move"].search([("id", "in", ids),
                                               ("company_id", "=", voucher.company_id.id)]).ids
        rows = []
        for item in history["rows"]:
            if item["invoice_id"] not in ids:
                continue
            invoice = self.env["account.move"].sudo().with_context({}).browse(item["invoice_id"]).exists()
            order = self._pos_credit_order(voucher, invoice)
            if order:
                rows.append(dict(item, pos_order_id=order.id, pos_reference=order.pos_reference or order.name))
        return {"rows": rows, "status": history["status"], "currency_id": voucher.currency_id.id,
                "basis": "current_native_invoice_allocations",
                "other_allocations_excluded": len(rows) != len(history["rows"]) or history.get("other_matches_hidden", False)}

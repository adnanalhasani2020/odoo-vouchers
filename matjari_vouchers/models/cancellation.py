from odoo import api, fields, models, _
from odoo.exceptions import AccessError, ValidationError

from .voucher import clean_text, SIDES


class VoucherCancellation(models.Model):
    _inherit = "matjari.voucher.request"

    cancellation_state = fields.Selection([
        ("none", "None"), ("pending", "Pending"), ("rejected", "Rejected"),
        ("agreed", "Agreed"), ("resolved", "Resolved"), ("withdrawn", "Withdrawn"),
    ], default="none", required=True, copy=False)
    cancellation_side = fields.Selection(SIDES, copy=False)
    cancellation_reason = fields.Text(copy=False)

    def _summary(self):
        data = super()._summary()
        data.update(cancellation_state=self.cancellation_state,
                    cancellation_side=self.cancellation_side or None,
                    cancellation_reason=self.cancellation_reason or "")
        return data

    @api.model
    def _cancel_request(self, voucher_id, revision, reason, company_id=None):
        side, voucher = self._get(voucher_id, company_id, lock=True)
        voucher._check_revision(revision)
        reason = clean_text(reason, 1000)
        if not reason:
            raise ValidationError(_("Cancellation reason required."))
        if voucher.state not in ("accepted", "confirmed") or voucher.cancellation_state not in ("none", "rejected", "withdrawn"):
            raise ValidationError(_("Request is not eligible for cancellation review."))
        voucher.write({"cancellation_state": "pending", "cancellation_side": side,
                       "cancellation_reason": reason, "revision": voucher.revision + 1})
        voucher._event(self.env.uid, side, "cancel_request", reason)
        return voucher._summary()

    @api.model
    def _cancel_decide(self, voucher_id, revision, accept, reason="", company_id=None):
        side, voucher = self._get(voucher_id, company_id, lock=True)
        voucher._check_revision(revision)
        reason = clean_text(reason, 1000)
        if type(accept) is not bool:
            raise ValidationError(_("Expected a boolean decision."))
        if voucher.state not in ("accepted", "confirmed") or voucher.cancellation_state != "pending":
            raise ValidationError(_("No pending cancellation."))
        if side == voucher.cancellation_side:
            raise AccessError(_("The other side must decide."))
        if not accept and not reason:
            raise ValidationError(_("Rejection reason required."))
        values = {"revision": voucher.revision + 1}
        if not accept:
            values["cancellation_state"] = "rejected"
        elif voucher.payment_id:
            # Agreement alone cannot cancel or reverse a financial document.
            values["cancellation_state"] = "agreed"
        else:
            values.update(state="cancelled", cancellation_state="resolved")
        voucher.write(values)
        voucher._event(self.env.uid, side, "cancel_accept" if accept else "cancel_reject", reason)
        return voucher._summary()

    @api.model
    def _cancel_resolve(self, voucher_id, revision, company_id, reason):
        side, voucher = self._get(voucher_id, company_id, lock=True)
        voucher._check_revision(revision)
        if side != "merchant":
            raise AccessError(_("Merchant accountant required."))
        self._require_finance()
        reason = clean_text(reason, 1000)
        if not reason or voucher.state != "accepted" or voucher.cancellation_state != "agreed" or not voucher.payment_id:
            raise ValidationError(_("Agreed linked cancellation and explanation required."))
        payment = self.with_context({}, allowed_company_ids=[voucher.company_id.id]).env["account.payment"].search([
            ("id", "=", voucher.payment_id.id), ("company_id", "=", voucher.company_id.id)], limit=1)
        if not payment:
            raise AccessError(_("Payment unavailable."))
        self.env.cr.execute("SELECT id FROM account_payment WHERE id = %s FOR UPDATE", [payment.id])
        payment.invalidate_recordset()
        if not payment.move_id:
            raise ValidationError(_("Native canceled accounting entry must be retained."))
        self.env.cr.execute("SELECT id FROM account_move WHERE id = %s FOR UPDATE", [payment.move_id.id])
        payment.move_id.invalidate_recordset()
        if (payment.state != "canceled" or payment.move_id.state != "cancel"
                or payment.move_id.reversal_move_ids.filtered(lambda m: m.state != "cancel")):
            raise ValidationError(_("Resolve the payment through native Odoo cancellation first. Use the separate reversal workflow for reversed entries."))
        voucher.write({"state": "cancelled", "cancellation_state": "resolved",
                       "revision": voucher.revision + 1})
        voucher._event(self.env.uid, side, "cancel_resolve", reason)
        return voucher._summary()


    @api.model
    def _cancel_withdraw(self, voucher_id, revision, company_id=None):
        side, voucher = self._get(voucher_id, company_id, lock=True)
        voucher._check_revision(revision)
        if voucher.state not in ("accepted", "confirmed") or voucher.cancellation_state != "pending" or side != voucher.cancellation_side:
            raise AccessError(_("Only the requesting side may withdraw pending cancellation."))
        voucher.write({"cancellation_state": "withdrawn", "revision": voucher.revision + 1})
        voucher._event(self.env.uid, side, "cancel_withdraw")
        return voucher._summary()

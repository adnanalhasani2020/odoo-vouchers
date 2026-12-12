from collections import Counter

from odoo import api, fields, models, _
from odoo.exceptions import AccessError, ValidationError
from odoo.addons.matjari_merchant_accounts.models.merchant import record_id

from .voucher import clean_text


class VoucherReversal(models.Model):
    _inherit = "matjari.voucher.request"

    reversal_move_id = fields.Many2one("account.move", ondelete="restrict", copy=False, index=True)
    _unique_reversal = models.Constraint("UNIQUE(reversal_move_id)", "Reversal already linked.")

    def _reversal_matches(self, reversal):
        self.ensure_one()
        return self._matches_native_reversal(self, reversal)

    @api.model
    def _matches_native_reversal(self, voucher, reversal):
        original = voucher.payment_id.move_id
        if (not original or not reversal or original.state != "posted"
                or not voucher._matches_payment(voucher.payment_id)
                or original.move_type != "entry" or reversal.move_type != "entry"
                or reversal.state != "posted" or reversal.reversed_entry_id != original
                or reversal.company_id != voucher.company_id
                or reversal.journal_id != original.journal_id
                or reversal.date < original.date
                or original.reversal_move_ids.filtered(lambda m: m.state != "cancel") != reversal
                or reversal.reversal_move_ids.filtered(lambda m: m.state != "cancel")):
            return False

        def signature(move, sign):
            return Counter(
                (line.account_id.id, line.partner_id.id, line.currency_id.id,
                 move.company_currency_id.round(sign * line.balance),
                 line.currency_id.round(sign * line.amount_currency))
                for line in move.line_ids
            )

        return bool(original.line_ids and signature(original, -1) == signature(reversal, 1))

    def _payment_status(self):
        self.ensure_one()
        if self.reversal_move_id:
            return "reversed" if self.state == "cancelled" and self._reversal_matches(self.reversal_move_id) else "needs_review"
        if self.payment_id.move_id.reversal_move_ids.filtered(lambda m: m.state == "posted"):
            return "needs_review"
        return super()._payment_status()

    def _summary(self):
        data = super()._summary()
        data["reversal_move_id"] = self.reversal_move_id.id or None
        return data

    @api.model
    def _reversal_context(self, voucher_id, revision, company_id, reason):
        side, voucher = self._get(voucher_id, company_id, lock=True)
        voucher._check_revision(revision)
        if side != "merchant":
            raise AccessError(_("Merchant accountant required."))
        self._require_finance()
        reason = clean_text(reason, 1000)
        if (not reason or voucher.state != "accepted" or voucher.cancellation_state != "agreed"
                or not voucher.payment_id or voucher.reversal_move_id):
            raise ValidationError(_("An agreed linked cancellation and reason are required."))
        env = self._native_env(voucher)
        payment = env["account.payment"].search([("id", "=", voucher.payment_id.id),
                                                 ("company_id", "=", voucher.company_id.id)], limit=1)
        if not payment:
            raise AccessError(_("Payment unavailable."))
        self.env.cr.execute("SELECT id FROM account_payment WHERE id = %s FOR UPDATE", [payment.id])
        payment.invalidate_recordset()
        move = env["account.move"].search([("id", "=", payment.move_id.id),
                                          ("company_id", "=", voucher.company_id.id)], limit=1)
        if not move:
            raise AccessError(_("Original entry unavailable."))
        self.env.cr.execute("SELECT id FROM account_move WHERE id = %s FOR UPDATE", [move.id])
        move.invalidate_recordset()
        voucher.invalidate_recordset()
        if move.state != "posted" or not voucher._matches_payment(payment.sudo().with_context({})):
            raise ValidationError(_("Original payment is no longer a matching posted payment."))
        return voucher, move, reason

    @api.model
    def _finish_reversal(self, voucher, reversal, reason, event):
        if not voucher._reversal_matches(reversal.sudo().with_context({})):
            raise ValidationError(_("A single exact posted native reversal is required."))
        if self._records().search_count([("reversal_move_id", "=", reversal.id)]):
            raise ValidationError(_("Reversal already linked."))
        voucher.write({"reversal_move_id": reversal.id, "state": "cancelled",
                       "cancellation_state": "resolved", "revision": voucher.revision + 1})
        voucher._event(self.env.uid, "merchant", event, reason)
        return voucher._summary()

    @api.model
    def _link_reversal(self, voucher_id, revision, company_id, reversal_id, reason):
        voucher, original, reason = self._reversal_context(voucher_id, revision, company_id, reason)
        reversal = original.env["account.move"].search([
            ("id", "=", record_id(reversal_id)), ("company_id", "=", voucher.company_id.id),
            ("reversed_entry_id", "=", original.id)], limit=1)
        if not reversal:
            raise AccessError(_("Reversal unavailable."))
        self.env.cr.execute("SELECT id FROM account_move WHERE id = %s FOR UPDATE", [reversal.id])
        reversal.invalidate_recordset()
        return self._finish_reversal(voucher, reversal, reason, "link_reversal")

    @api.model
    def _create_reversal(self, voucher_id, revision, company_id, confirmed, reason):
        if confirmed is not True:
            raise ValidationError(_("Explicit accountant confirmation required."))
        voucher, original, reason = self._reversal_context(voucher_id, revision, company_id, reason)
        if not voucher.company_id.matjari_voucher_posting_enabled:
            raise AccessError(_("Voucher posting is disabled for this company."))
        # Narrow pilot: never undo invoice/bank reconciliation automatically.
        # Other cases must be corrected natively and linked by the accountant.
        payment = original.origin_payment_id
        lines = original.line_ids
        if (payment.id != voucher.payment_id.id or original.move_type != "entry"
                or original.journal_id.type != "cash" or voucher.method != "cash"
                or voucher.currency_id != voucher.company_id.currency_id
                or len(lines) != 2 or any(l.currency_id != voucher.currency_id for l in lines)
                or len(lines.filtered(lambda l: l.account_id.account_type == "asset_receivable")) != 1
                or len(lines.filtered(lambda l: l.account_id.account_type == "asset_cash")) != 1
                or any(l.matched_debit_ids or l.matched_credit_ids or l.tax_line_id or l.tax_ids for l in lines)
                or payment.reconciled_invoice_ids or payment.reconciled_bill_ids or payment.reconciled_statement_line_ids
                or original.reversal_move_ids.filtered(lambda m: m.state != "cancel")):
            raise ValidationError(_("Use native Odoo correction for reconciled, complex or non-cash entries."))
        today = fields.Date.today()
        if original.date > today:
            raise ValidationError(_("Original accounting date is in the future."))
        reversal = original._reverse_moves([{
            "date": today, "journal_id": original.journal_id.id,
            "ref": "Matjari voucher reversal %s" % voucher.id,
        }], cancel=True)
        if len(reversal) != 1 or reversal.date != today:
            raise ValidationError(_("Native reversal date was changed by accounting rules."))
        return self._finish_reversal(voucher, reversal, reason, "create_reversal")

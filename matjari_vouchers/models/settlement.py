from odoo import api, fields, models, _
from odoo.exceptions import AccessError, ValidationError
from odoo.addons.matjari_merchant_accounts.models.merchant import record_id

from .voucher import positive_amount


class VoucherSettlement(models.Model):
    _inherit = "matjari.voucher.request"

    @api.model
    def _settlement_context(self, voucher_id, company_id, lock=False):
        side, voucher = self._get(voucher_id, company_id, lock=lock)
        if side != "merchant":
            raise AccessError(_("Merchant accountant required."))
        self._require_finance()
        if (voucher.state != "accepted" or voucher.cancellation_state in ("pending", "agreed", "resolved")
                or voucher._payment_status() != "linked" or voucher.kind != "receipt"):
            raise ValidationError(_("An accepted linked receipt without cancellation is required."))
        self._require_active(voucher.account_id)
        self._require_contact(voucher.account_id, voucher.partner_snapshot_id)
        return voucher, self._native_settlement_line(voucher, lock)

    @api.model
    def _native_settlement_line(self, voucher, lock=False):
        self._require_finance()
        env = self._native_env(voucher)
        payment = env["account.payment"].search([
            ("id", "=", voucher.payment_id.id), ("company_id", "=", voucher.company_id.id)], limit=1)
        if not payment:
            raise AccessError(_("Payment unavailable."))
        if lock:
            self.env.cr.execute("SELECT id FROM account_payment WHERE id = %s FOR UPDATE", [payment.id])
            payment.invalidate_recordset()
            self.env.cr.execute("SELECT id FROM account_move WHERE id = %s FOR UPDATE", [payment.move_id.id])
            payment.move_id.invalidate_recordset()
            voucher.invalidate_recordset()
            if voucher._payment_status() != "linked":
                raise ValidationError(_("Payment changed. Refresh."))
        account_type = self._settlement_account_type(voucher)
        lines = payment.move_id.line_ids.filtered(lambda l: l.account_id.account_type == account_type)
        if (len(lines) != 1 or lines.partner_id.id != voucher.partner_snapshot_id.id
                or lines.currency_id.id != voucher.currency_id.id
                or voucher.currency_id != voucher.company_id.currency_id
                or lines.balance * self._invoice_sign(voucher) >= 0 or not lines.account_id.reconcile):
            raise ValidationError(_("Use native accounting for complex or foreign-currency reconciliation."))
        return lines

    @api.model
    def _settlement_account_type(self, voucher):
        return "asset_receivable" if voucher._payment_partner_type() == "customer" else "liability_payable"

    @api.model
    def _invoice_sign(self, voucher):
        return 1 if voucher._payment_partner_type() == "customer" else -1

    @api.model
    def _invoice_domain(self, voucher, payment_line):
        return [("company_id", "=", voucher.company_id.id),
                ("partner_id", "=", voucher.partner_snapshot_id.id),
                ("move_type", "=", "out_invoice" if self._invoice_sign(voucher) == 1 else "in_invoice"), ("state", "=", "posted"),
                ("currency_id", "=", voucher.currency_id.id),
                ("date", "<=", fields.Date.today())]

    def _eligible_invoice_line(self, voucher, payment_line, invoice):
        if (not invoice or invoice.reversal_move_ids.filtered(lambda m: m.state != "cancel")):
            return payment_line.browse()
        lines = invoice.line_ids.filtered(lambda l: l.account_id.account_type == self._settlement_account_type(voucher))
        if (len(lines) != 1 or lines.account_id != payment_line.account_id
                or lines.partner_id.id != voucher.partner_snapshot_id.id
                or lines.currency_id != payment_line.currency_id
                or lines.amount_residual * self._invoice_sign(voucher) <= 0 or lines.balance * self._invoice_sign(voucher) <= 0
                or any(t.tax_exigibility == "on_payment" for t in invoice.line_ids.tax_ids)
                or any(t.tax_exigibility == "on_payment" for t in invoice.line_ids.tax_line_id)):
            return payment_line.browse()
        return lines

    @api.model
    def _settlement_options(self, voucher_id, company_id, before_id=None):
        voucher, line = self._settlement_context(voucher_id, company_id)
        return self._native_settlement_options(voucher, line, before_id)

    @api.model
    def _native_settlement_options(self, voucher, line, before_id=None):
        sign = self._invoice_sign(voucher)
        available = max(0, -sign * line.amount_residual)
        domain = self._invoice_domain(voucher, line)
        if before_id is not None:
            domain.append(("id", "<", record_id(before_id)))
        invoices = line.env["account.move"].search(domain, order="id desc", limit=51)
        rows = []
        for invoice in invoices[:50]:
            target = self._eligible_invoice_line(voucher, line, invoice)
            if target and available > 0:
                rows.append({"invoice_id": invoice.id, "name": invoice.name,
                             "residual": sign * target.amount_residual,
                             "suggested_amount": min(available, sign * target.amount_residual),
                             "suggested_amount_text": format(voucher.currency_id.round(min(available, sign * target.amount_residual)), ".6f").rstrip("0").rstrip(".")})
        return {"revision": voucher.revision, "available": available,
                "currency_id": voucher.currency_id.id, "rows": rows,
                "next_before_id": invoices[49].id if len(invoices) > 50 else None}

    @api.model
    def _settle_invoice(self, voucher_id, revision, company_id, invoice_id, confirmed, expected_amount=None):
        if confirmed is not True:
            raise ValidationError(_("Explicit reconciliation confirmation required."))
        with self.env.cr.savepoint():
            voucher, line = self._settlement_context(voucher_id, company_id, lock=True)
            voucher._check_revision(revision)
            invoice, expected = self._native_settle(voucher, line, invoice_id, expected_amount)
            voucher.write({"revision": voucher.revision + 1})
            voucher._event(self.env.uid, "merchant", "settle_invoice", str(invoice.id))
            return {"voucher": voucher._summary(), "invoice_id": invoice.id,
                    "allocated": expected, "currency_id": voucher.currency_id.id}

    @api.model
    def _native_settle(self, voucher, line, invoice_id, expected_amount):
        if not voucher.company_id.matjari_voucher_posting_enabled:
            raise AccessError(_("Voucher accounting operations are disabled."))
        sign = self._invoice_sign(voucher)
        invoice = line.env["account.move"].search(self._invoice_domain(voucher, line) + [
            ("id", "=", record_id(invoice_id))], limit=1)
        if not invoice:
            raise AccessError(_("Invoice unavailable."))
        self.env.cr.execute("SELECT id FROM account_move WHERE id = %s FOR UPDATE", [invoice.id])
        invoice.invalidate_recordset()
        target = self._eligible_invoice_line(voucher, line, invoice)
        if not target:
            raise ValidationError(_("Invoice not eligible for this settlement."))
        self.env.cr.execute("SELECT id FROM account_move_line WHERE id IN %s ORDER BY id FOR UPDATE",
                            [tuple(sorted((line.id, target.id)))])
        (line | target).invalidate_recordset()
        invoice.invalidate_recordset()
        if (invoice.state != "posted" or target != self._eligible_invoice_line(voucher, line, invoice)
                or line.amount_residual * sign >= 0 or target.amount_residual * sign <= 0):
            raise ValidationError(_("Residuals changed. Refresh."))
        expected = min(-sign * line.amount_residual, sign * target.amount_residual)
        if (expected_amount is None or voucher.currency_id.compare_amounts(
                float(positive_amount(expected_amount, voucher.currency_id.rounding)), expected) != 0):
            raise ValidationError(_("Allocation amount changed. Refresh and confirm again."))
        prior = line.matched_debit_ids | line.matched_credit_ids
        (line | target).reconcile()
        line.invalidate_recordset()
        new = (line.matched_debit_ids | line.matched_credit_ids) - prior
        debit, credit = (target, line) if sign == 1 else (line, target)
        if (not new or any(p.debit_move_id != debit or p.credit_move_id != credit for p in new)
                or voucher.currency_id.compare_amounts(sum(new.mapped("amount")), expected) != 0):
            raise ValidationError(_("Native reconciliation did not match the expected amount."))
        return invoice, expected

    @api.model
    def _settlement_history(self, voucher_id, company_id=None):
        _, voucher = self._get(voucher_id, company_id)
        return self._native_settlement_history(voucher)

    @api.model
    def _native_settlement_history(self, voucher):
        account_type = self._settlement_account_type(voucher)
        invoice_types = ("out_invoice", "out_refund") if self._invoice_sign(voucher) == 1 else ("in_invoice", "in_refund")
        # Native current allocation, not a second ledger and not historical allocation.
        if voucher._payment_status() != "linked":
            return {"rows": [], "available": None, "status": voucher._payment_status()}
        lines = voucher.payment_id.move_id.line_ids.filtered(lambda l: l.account_id.account_type == account_type)
        rows = {}
        hidden = False
        for line in lines:
            for partial in line.matched_debit_ids | line.matched_credit_ids:
                debit = partial.debit_move_id == line
                other = partial.credit_move_id if debit else partial.debit_move_id
                invoice = other.move_id
                if (invoice.company_id != voucher.company_id or invoice.partner_id != voucher.partner_snapshot_id
                        or other.partner_id != voucher.partner_snapshot_id or invoice.state != "posted"
                        or invoice.move_type not in invoice_types
                        or other.account_id.account_type != account_type
                        or line.currency_id != voucher.currency_id):
                    hidden = True
                    continue
                row = rows.setdefault(invoice.id, {"invoice_id": invoice.id, "name": invoice.name,
                    "kind": invoice.move_type, "amount": 0})
                row["amount"] += partial.debit_amount_currency if debit else partial.credit_amount_currency
        for row in rows.values():
            row["amount"] = voucher.currency_id.round(row["amount"])
        return {"rows": list(rows.values()), "currency_id": voucher.currency_id.id,
                "available": voucher.currency_id.round(sum(abs(l.amount_residual_currency) for l in lines))
                if lines and all(l.currency_id == voucher.currency_id for l in lines) else None,
                "other_matches_hidden": hidden, "status": "linked"}

import hashlib
import json
import math

from odoo import api, models, _
from odoo.exceptions import AccessError, ValidationError
from odoo.addons.matjari_merchant_accounts.models.merchant import record_id


class VoucherCrossCurrency(models.Model):
    _inherit = "matjari.voucher.request"

    @api.model
    def _cross_domain(self, voucher, line):
        # One currency must be the company currency. Two different foreign
        # currencies are not covered by this limited workflow.
        if not voucher.company_id.matjari_voucher_foreign_currency_enabled:
            raise AccessError(_("Foreign-currency operations are disabled."))
        domain = [term for term in self._invoice_domain(voucher, line) if term[0] != "currency_id"]
        if line.currency_id == line.company_currency_id:
            domain.append(("currency_id", "!=", line.currency_id.id))
        else:
            domain.append(("currency_id", "=", line.company_currency_id.id))
        return domain

    @api.model
    def _cross_pair(self, voucher, line, invoice_id, lock=False):
        invoice = line.env["account.move"].search(self._cross_domain(voucher, line) + [
            ("id", "=", record_id(invoice_id))], limit=1)
        if not invoice:
            raise AccessError(_("Eligible invoice unavailable."))
        if lock:
            self.env.cr.execute("SELECT id FROM account_move WHERE id = %s FOR UPDATE", [invoice.id])
            invoice.invalidate_recordset()
        target = self._eligible_invoice_line(voucher, line, invoice, cross_currency=True)
        if not target:
            raise ValidationError(_("Invoice not eligible for cross-currency settlement."))
        if lock:
            self.env.cr.execute("SELECT id FROM account_move_line WHERE id IN %s ORDER BY id FOR UPDATE",
                                [tuple(sorted((line.id, target.id)))])
            (line | target).invalidate_recordset()
            invoice.invalidate_recordset()
        if (invoice.state != "posted" or self._eligible_invoice_line(
                voucher, line, invoice, cross_currency=True) != target
                or not target.currency_id.active or not line.currency_id.active
                or target.currency_id == line.currency_id
                or line.company_currency_id not in (target.currency_id, line.currency_id)
                or (line | target).matched_debit_ids or (line | target).matched_credit_ids):
            raise ValidationError(_("Use native accounting for previously matched or complex cross-currency entries."))
        foreign = target.currency_id if line.currency_id == line.company_currency_id else line.currency_id
        # Native preview may consult the historical rate for the base-currency
        # line. Refuse missing or future-only rates rather than using fallback.
        base = line if line.currency_id == line.company_currency_id else target
        date = base.move_id.invoice_date or base.date
        rate, rate_date = foreign._get_rates(line.company_id, date)[foreign.id]
        if not rate_date or rate_date > date or not math.isfinite(rate) or rate <= 0:
            raise ValidationError(_("A valid historical native exchange rate is required."))
        return invoice, target

    @api.model
    def _cross_native_plan(self, voucher, line, target):
        sign = self._invoice_sign(voucher)
        debit, credit = (target, line) if sign == 1 else (line, target)
        if any(not aml.amount_residual or not aml.amount_residual_currency for aml in (debit, credit)):
            raise ValidationError(_("Both entries must have nonzero residuals."))
        if debit.amount_residual <= 0 or credit.amount_residual >= 0:
            raise ValidationError(_("Unexpected journal item signs."))
        def values(aml):
            return {"aml": aml, "amount_residual": aml.amount_residual,
                    "amount_residual_currency": aml.amount_residual_currency, "parent_state": aml.parent_state}
        # This is Odoo's own calculation, with in-memory dictionaries only.
        dv, cv = values(debit), values(credit)
        result = (line | target)._prepare_reconciliation_single_partial(dv, cv)
        partial = result.get("partial_values")
        if not partial:
            raise ValidationError(_("Native reconciliation produced no allocation."))
        def text_amount(currency, amount):
            return format(currency.round(amount), ".6f").rstrip("0").rstrip(".") or "0"
        pay_key, inv_key = ("credit_amount_currency", "debit_amount_currency") if sign == 1 else (
            "debit_amount_currency", "credit_amount_currency")
        pay_amount, inv_amount = partial[pay_key], partial[inv_key]
        if (line.currency_id.compare_amounts(pay_amount, 0) <= 0
                or target.currency_id.compare_amounts(inv_amount, 0) <= 0
                or line.currency_id.compare_amounts(pay_amount, abs(line.amount_residual_currency)) > 0
                or target.currency_id.compare_amounts(inv_amount, abs(target.amount_residual_currency)) > 0):
            raise ValidationError(_("Native allocation exceeds available amount."))
        pay_after, inv_after = (cv, dv) if sign == 1 else (dv, cv)
        plan = {"revision": voucher.revision, "invoice_id": target.move_id.id,
                "invoice_name": target.move_id.name,
                "payment_currency_id": line.currency_id.id, "payment_currency": line.currency_id.name,
                "invoice_currency_id": target.currency_id.id, "invoice_currency": target.currency_id.name,
                "company_currency_id": line.company_currency_id.id,
                "company_amount": text_amount(line.company_currency_id, partial["amount"]),
                "payment_amount": text_amount(line.currency_id, pay_amount),
                "invoice_amount": text_amount(target.currency_id, inv_amount),
                "payment_before": text_amount(line.currency_id, abs(line.amount_residual_currency)),
                "invoice_before": text_amount(target.currency_id, abs(target.amount_residual_currency)),
                "payment_after": text_amount(line.currency_id, abs(pay_after["amount_residual_currency"])),
                "invoice_after": text_amount(target.currency_id, abs(inv_after["amount_residual_currency"])),
                "payment_company_after": text_amount(line.company_currency_id, pay_after["amount_residual"]),
                "invoice_company_after": text_amount(line.company_currency_id, inv_after["amount_residual"]),
                "exchange_expected": bool(result.get("exchange_values"))}
        # Bind preview to the original native lines, booked balances and revision.
        fingerprint = dict(plan, payment_line=line.id, invoice_line=target.id,
                           payment_balance=line.balance, invoice_balance=target.balance,
                           payment_company_before=line.amount_residual,
                           invoice_company_before=target.amount_residual)
        plan["token"] = hashlib.sha256(json.dumps(fingerprint, sort_keys=True).encode()).hexdigest()
        return plan

    @api.model
    def _native_cross_options(self, voucher, line, before_id=None):
        domain = self._cross_domain(voucher, line)
        if before_id is not None:
            domain.append(("id", "<", record_id(before_id)))
        invoices = line.env["account.move"].search(domain, order="id desc", limit=51)
        rows = []
        for invoice in invoices[:50]:
            try:
                _, target = self._cross_pair(voucher, line, invoice.id)
                rows.append(self._cross_native_plan(voucher, line, target))
            except ValidationError:
                continue
        return {"revision": voucher.revision, "rows": rows,
                "next_before_id": invoices[49].id if len(invoices) > 50 else None}

    @api.model
    def _native_cross_confirm(self, voucher, line, invoice_id, token):
        if not voucher.company_id.matjari_voucher_posting_enabled:
            raise AccessError(_("Voucher accounting operations are disabled."))
        invoice, target = self._cross_pair(voucher, line, invoice_id, lock=True)
        plan = self._cross_native_plan(voucher, line, target)
        if not isinstance(token, str) or token != plan["token"]:
            raise ValidationError(_("Native allocation changed. Preview again."))
        sign = self._invoice_sign(voucher)
        debit, credit = (target, line) if sign == 1 else (line, target)
        (line | target).reconcile()
        (line | target).invalidate_recordset()
        partials = (line | target).matched_debit_ids | (line | target).matched_credit_ids
        direct = partials.filtered(lambda p: p.debit_move_id == debit and p.credit_move_id == credit)
        pay_field, inv_field = ("credit_amount_currency", "debit_amount_currency") if sign == 1 else (
            "debit_amount_currency", "credit_amount_currency")
        if (not direct
                or line.currency_id.compare_amounts(sum(direct.mapped(pay_field)), float(plan["payment_amount"]))
                or target.currency_id.compare_amounts(sum(direct.mapped(inv_field)), float(plan["invoice_amount"]))
                or line.company_currency_id.compare_amounts(sum(direct.mapped("amount")), float(plan["company_amount"]))
                or line.currency_id.compare_amounts(abs(line.amount_residual_currency), float(plan["payment_after"]))
                or target.currency_id.compare_amounts(abs(target.amount_residual_currency), float(plan["invoice_after"]))
                or line.company_currency_id.compare_amounts(line.amount_residual, float(plan["payment_company_after"]))
                or line.company_currency_id.compare_amounts(target.amount_residual, float(plan["invoice_company_after"]))):
            raise ValidationError(_("Native settlement differs from the confirmed preview."))
        extra = partials - direct
        exchange = direct.exchange_move_id
        if bool(exchange) != plan["exchange_expected"]:
            raise ValidationError(_("Native exchange difference changed."))
        for part in extra:
            own = (part.debit_move_id | part.credit_move_id) & (line | target)
            other = (part.debit_move_id | part.credit_move_id) - own
            if (len(own) != 1 or len(other) != 1 or other.move_id not in exchange
                    or other.move_id.state != "posted" or other.company_id != line.company_id
                    or other.account_id != own.account_id):
                raise ValidationError(_("Unexpected additional native reconciliation."))
        return plan

    @api.model
    def _cross_options(self, voucher_id, company_id, before_id=None):
        voucher, line = self._settlement_context(voucher_id, company_id)
        return self._native_cross_options(voucher, line, before_id)

    @api.model
    def _cross_confirm(self, voucher_id, revision, company_id, invoice_id, token, confirmed):
        if confirmed is not True:
            raise ValidationError(_("Explicit confirmation required."))
        with self.env.cr.savepoint():
            voucher, line = self._settlement_context(voucher_id, company_id, lock=True)
            voucher._check_revision(revision)
            plan = self._native_cross_confirm(voucher, line, invoice_id, token)
            voucher.write({"revision": voucher.revision + 1})
            voucher._event(self.env.uid, "merchant", "settle_cross_currency", str(invoice_id))
            return {"voucher": voucher._summary(), "allocation": plan}

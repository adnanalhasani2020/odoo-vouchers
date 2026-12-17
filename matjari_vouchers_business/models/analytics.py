from datetime import date

from odoo import api, models, _
from odoo.exceptions import ValidationError
from odoo.addons.matjari_merchant_accounts.models.merchant import record_id


class BusinessVoucherAnalytics(models.Model):
    _inherit = "matjari.business.voucher"

    @api.model
    def _activity_report(self, company_id, start_date, end_date, counterparty_id=None):
        company = self._actor_company(company_id)
        try:
            if not isinstance(start_date, str) or not isinstance(end_date, str):
                raise ValueError()
            start, end = date.fromisoformat(start_date), date.fromisoformat(end_date)
            if start.isoformat() != start_date or end.isoformat() != end_date:
                raise ValueError()
        except ValueError:
            raise ValidationError(_("Use ISO calendar dates."))
        if start > end or (end - start).days > 366:
            raise ValidationError(_("Choose a period of at most 367 days."))
        domain = ["|", ("payer_id", "=", company.id), ("payee_id", "=", company.id),
                  ("payment_date", ">=", start), ("payment_date", "<=", end)]
        if counterparty_id is not None:
            other = record_id(counterparty_id)
            if other == company.id:
                raise ValidationError(_("Counterparty must be distinct."))
            domain += ["|", ("payer_id", "=", other), ("payee_id", "=", other)]
        groups = self._records()._read_group(domain,
            ["payer_id", "payee_id", "currency_id", "state"], ["__count", "amount:sum"])
        rows = []
        for payer, payee, currency, state, count, amount in groups:
            outgoing = payer.id == company.id
            other = payee if outgoing else payer
            rows.append({"counterparty_id": other.id, "counterparty": other.name,
                         "direction": "pay" if outgoing else "receive", "currency_id": currency.id,
                         "currency": currency.name, "state": state, "count": count,
                         "requested_amount": currency.round(amount or 0)})
        return {"start_date": start_date, "end_date": end_date,
                "basis": "request_payment_date_current_state", "accounting_totals": False,
                "rows": rows}

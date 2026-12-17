from datetime import date

from odoo import api, fields, models, _
from odoo.exceptions import ValidationError


class VoucherAnalytics(models.Model):
    _inherit = "matjari.voucher.request"

    @api.model
    def _activity_report(self, start_date, end_date, company_id=None, account_id=None):
        try:
            if not isinstance(start_date, str) or not isinstance(end_date, str):
                raise ValueError()
            start = date.fromisoformat(start_date)
            end = date.fromisoformat(end_date)
            if start.isoformat() != start_date or end.isoformat() != end_date:
                raise ValueError()
        except ValueError:
            raise ValidationError(_("Use ISO calendar dates."))
        if start > end or (end - start).days > 366:
            raise ValidationError(_("Choose a period of at most 367 days."))
        _, domain = self._inbox_domain(company_id, account_id)
        domain += [("payment_date", ">=", start), ("payment_date", "<=", end)]
        rows = self._records()._read_group(domain, ["currency_id", "kind", "state"],
                                            ["__count", "amount:sum"])
        return {"start_date": start_date, "end_date": end_date,
                "basis": "request_payment_date_current_state",
                "rows": [{"currency_id": c.id, "currency": c.name, "kind": k,
                          "state": state, "count": n, "requested_amount": c.round(amount or 0)}
                         for c, k, state, n, amount in rows],
                "accounting_totals": False}

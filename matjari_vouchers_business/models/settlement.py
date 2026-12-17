from odoo import api, models, _
from odoo.exceptions import ValidationError


class BusinessVoucherSettlement(models.Model):
    _inherit = "matjari.business.voucher"

    @api.model
    def _settlement_context(self, company_id, request_id, lock=False):
        company, row = self._get(company_id, request_id, lock=lock)
        own = row._side(company)
        other = row.payee_id if company == row.payer_id else row.payer_id
        self._allowed_pair(company, other)
        if lock:
            self._lock_pair(company, other)
            self._allowed_pair(company, other)
        if (row.state != "accepted" or row.cancellation_state in ("pending", "agreed", "resolved")
                or any(s._payment_status() != "linked" for s in row.side_ids)):
            raise ValidationError(_("Both native payments must be recorded and valid."))
        self._validate_shared_currency(row.payer_id, row.payee_id, row.currency_id)
        if own.partner_snapshot_id != self._company_partner(other):
            raise ValidationError(_("Company identity or currency changed."))
        service = self.env["matjari.voucher.request"].with_context({})
        line = service._native_settlement_line(own, lock)
        return company, row, own, service, line

    @api.model
    def _settlement_options(self, company_id, request_id, before_id=None):
        company, row, own, service, line = self._settlement_context(company_id, request_id)
        return service._native_settlement_options(own, line, before_id)

    @api.model
    def _settle_invoice(self, company_id, request_id, revision, invoice_id, confirmed, expected_amount):
        if confirmed is not True:
            raise ValidationError(_("Explicit confirmation required."))
        with self.env.cr.savepoint():
            company, row, own, service, line = self._settlement_context(company_id, request_id, lock=True)
            row._check_revision(revision)
            invoice, allocated = service._native_settle(own, line, invoice_id, expected_amount)
            row.write({"revision": row.revision + 1})
            # Do not include private invoice IDs or allocations in shared history.
            row._event(company, self.env.uid, "settle_invoice")
            return {"voucher": row._summary(company), "invoice_id": invoice.id,
                    "allocated": allocated, "currency_id": row.currency_id.id}

    @api.model
    def _settlement_history(self, company_id, request_id):
        company, row = self._get(company_id, request_id)
        own = row._side(company)
        service = self.env["matjari.voucher.request"].with_context({})
        if own.payment_id:
            payment = service._native_env(own)["account.payment"].search([
                ("id", "=", own.payment_id.id), ("company_id", "=", company.id)], limit=1)
            if not payment:
                return {"rows": [], "available": None, "status": "unavailable"}
        # Restrict even the read-only native allocation IDs to actual actor visibility.
        result = service._native_settlement_history(own)
        ids = [r["invoice_id"] for r in result["rows"]]
        permitted = service._native_env(own)["account.move"].search([
            ("id", "in", ids), ("company_id", "=", company.id)]).ids
        filtered = [r for r in result["rows"] if r["invoice_id"] in permitted]
        if len(filtered) != len(result["rows"]):
            result["other_matches_hidden"] = True
        result["rows"] = filtered
        return result

    @api.model
    def _settlement_batch_preview(self, company_id, request_id, invoice_ids):
        company, row, own, service, line = self._settlement_context(company_id, request_id)
        return service._native_batch_plan(own, line, invoice_ids)

    @api.model
    def _settlement_batch_confirm(self, company_id, request_id, revision, allocations, confirmed):
        if confirmed is not True:
            raise ValidationError(_("Explicit confirmation required."))
        with self.env.cr.savepoint():
            company, row, own, service, line = self._settlement_context(company_id, request_id, lock=True)
            row._check_revision(revision)
            plan = service._native_batch_confirm(own, line, allocations)
            row.write({"revision": row.revision + 1})
            row._event(company, self.env.uid, "settle_batch")
            return {"voucher": row._summary(company), "allocation": plan}

    @api.model
    def _cross_options(self, company_id, request_id, before_id=None):
        company, row, own, service, line = self._settlement_context(company_id, request_id)
        return service._native_cross_options(own, line, before_id)

    @api.model
    def _cross_confirm(self, company_id, request_id, revision, invoice_id, token, confirmed):
        if confirmed is not True:
            raise ValidationError(_("Explicit confirmation required."))
        with self.env.cr.savepoint():
            company, row, own, service, line = self._settlement_context(company_id, request_id, lock=True)
            row._check_revision(revision)
            plan = service._native_cross_confirm(own, line, invoice_id, token)
            row.write({"revision": row.revision + 1})
            row._event(company, self.env.uid, "settle_cross_currency")
            return {"voucher": row._summary(company), "allocation": plan}

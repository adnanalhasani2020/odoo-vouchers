from odoo import api, fields, models, _
from odoo.exceptions import AccessError, ValidationError
from odoo.addons.matjari_merchant_accounts.models.merchant import record_id
from odoo.addons.matjari_vouchers.models.voucher import clean_text


class BusinessVoucherCorrection(models.Model):
    _inherit = "matjari.business.voucher"

    cancellation_state = fields.Selection([
        ("none", "None"), ("pending", "Pending"), ("rejected", "Rejected"),
        ("withdrawn", "Withdrawn"), ("agreed", "Agreed"), ("resolved", "Resolved"),
    ], default="none", required=True, copy=False)
    cancellation_company_id = fields.Many2one("res.company", ondelete="restrict", copy=False)
    cancellation_actor_id = fields.Many2one("res.users", ondelete="restrict", copy=False)
    cancellation_reason = fields.Text(copy=False)

    def _summary(self, company):
        data = super()._summary(company)
        own = self._side(company)
        remote = self.side_ids - own
        data.update(cancellation_state=self.cancellation_state,
                    cancellation_company_id=self.cancellation_company_id.id or None,
                    cancellation_reason=self.cancellation_reason or "",
                    own_resolution=own.resolution, other_resolution=remote.resolution)
        if self.state == "cancelled":
            data["accounting_status"] = ("cancelled" if all(s._resolution_valid() for s in self.side_ids)
                                         else "needs_review")
        return data

    @api.model
    def _counter(self, company_id, request_id, revision, amount, payment_date, method,
                 reference="", note="", reason=""):
        company, row = self._get(company_id, request_id, lock=True)
        row._check_revision(revision)
        if row.state != "pending" or row.side_ids.mapped("payment_id"):
            raise ValidationError(_("Only unrecorded pending requests can be changed."))
        if company == row._proposer() or self.env.uid == row._proposer_actor().id:
            raise AccessError(_("The other company must propose the correction."))
        other = row.payee_id if company == row.payer_id else row.payer_id
        self._allowed_pair(company, other)
        self._lock_pair(company, other)
        self._allowed_pair(company, other)
        reason = clean_text(reason, 1000)
        if not reason:
            raise ValidationError(_("Correction reason required."))
        values = self.env["matjari.voucher.request"]._values(
            "receipt", row.currency_id.id, amount, payment_date, method, reference, note)
        values.pop("kind")
        values.pop("currency_id")
        if method == "bank" and not values["reference"]:
            raise ValidationError(_("Bank reference required."))
        values.update(amount=float(values["amount"]), proposer_id=company.id,
                      proposer_actor_id=self.env.uid, revision=row.revision + 1)
        row.write(values)
        row._event(company, self.env.uid, "counter", reason)
        return row._summary(company)

    @api.model
    def _cancel_request(self, company_id, request_id, revision, reason):
        company, row = self._get(company_id, request_id, lock=True)
        row._check_revision(revision)
        reason = clean_text(reason, 1000)
        if (not reason or row.state not in ("recipient_recorded", "accepted")
                or row.cancellation_state not in ("none", "rejected", "withdrawn")):
            raise ValidationError(_("A recorded request and cancellation reason are required."))
        row.write({"cancellation_state": "pending", "cancellation_company_id": company.id,
                   "cancellation_actor_id": self.env.uid, "cancellation_reason": reason,
                   "revision": row.revision + 1})
        row._event(company, self.env.uid, "cancel_request", reason)
        return row._summary(company)

    @api.model
    def _cancel_decide(self, company_id, request_id, revision, accept, reason=""):
        company, row = self._get(company_id, request_id, lock=True)
        row._check_revision(revision)
        if type(accept) is not bool or row.cancellation_state != "pending":
            raise ValidationError(_("A pending cancellation and boolean decision are required."))
        if company == row.cancellation_company_id or self.env.uid == row.cancellation_actor_id.id:
            raise AccessError(_("The other company must decide independently."))
        reason = clean_text(reason, 1000)
        if not accept and not reason:
            raise ValidationError(_("Rejection reason required."))
        row.write({"cancellation_state": "agreed" if accept else "rejected", "revision": row.revision + 1})
        row._event(company, self.env.uid, "cancel_accept" if accept else "cancel_reject", reason)
        return row._summary(company)

    @api.model
    def _cancel_withdraw(self, company_id, request_id, revision):
        company, row = self._get(company_id, request_id, lock=True)
        row._check_revision(revision)
        if row.cancellation_state != "pending" or company != row.cancellation_company_id:
            raise AccessError(_("Only the requesting company can withdraw pending cancellation."))
        row.write({"cancellation_state": "withdrawn", "revision": row.revision + 1})
        row._event(company, self.env.uid, "cancel_withdraw")
        return row._summary(company)

    @api.model
    def _cancel_resolve(self, company_id, request_id, revision, reason, reversal_id=None):
        # Native accounting correction is performed separately under each
        # company's own rules. This endpoint only verifies and links its result.
        with self.env.cr.savepoint():
            company, row = self._get(company_id, request_id, lock=True)
            row._check_revision(revision)
            reason = clean_text(reason, 1000)
            if row.cancellation_state != "agreed" or not reason:
                raise ValidationError(_("Agreed cancellation and explanation required."))
            own = row._side(company)
            if not own.payment_id or own.resolution != "none":
                raise ValidationError(_("One unresolved original payment required."))
            service = self.env["matjari.voucher.request"]
            env = service._native_env(own)
            payment = env["account.payment"].search([
                ("id", "=", own.payment_id.id), ("company_id", "=", company.id)], limit=1)
            if not payment:
                raise AccessError(_("Native payment unavailable."))
            self.env.cr.execute("SELECT id FROM account_payment WHERE id = %s FOR UPDATE", [payment.id])
            payment.invalidate_recordset()
            original = payment.move_id
            if not original or original.company_id.id != company.id:
                raise ValidationError(_("Original accounting entry must be retained."))
            self.env.cr.execute("SELECT id FROM account_move WHERE id = %s FOR UPDATE", [original.id])
            original.invalidate_recordset()
            values = {"resolution": "cancelled", "resolution_actor_id": self.env.uid,
                      "resolved_at": fields.Datetime.now()}
            if reversal_id is not None:
                reversal = env["account.move"].search([
                    ("id", "=", record_id(reversal_id)), ("company_id", "=", company.id),
                    ("reversed_entry_id", "=", original.id)], limit=1)
                if not reversal:
                    raise AccessError(_("Native reversal unavailable."))
                self.env.cr.execute("SELECT id FROM account_move WHERE id = %s FOR UPDATE", [reversal.id])
                reversal.invalidate_recordset()
                if not service._matches_native_reversal(own, reversal.sudo().with_context({})):
                    raise ValidationError(_("Exact native posted reversal required."))
                if (service._records().search_count([("reversal_move_id", "=", reversal.id)])
                        or self.env["matjari.business.voucher.side"].sudo().search_count(
                            [("reversal_move_id", "=", reversal.id)])):
                    raise ValidationError(_("Reversal already linked."))
                values.update(resolution="reversed", reversal_move_id=reversal.id)
            elif not own._native_cancel_valid():
                raise ValidationError(_("Cancel the original payment in native Odoo first."))
            own.write(values)
            all_resolved = all(s._resolution_valid() for s in row.side_ids)
            row.write({"revision": row.revision + 1, **(
                {"state": "cancelled", "cancellation_state": "resolved"} if all_resolved else {})})
            row._event(company, self.env.uid, "cancel_resolve", reason)
            return row._summary(company)


class BusinessSideCorrection(models.Model):
    _inherit = "matjari.business.voucher.side"

    resolution = fields.Selection([("none", "None"), ("cancelled", "Cancelled"),
                                   ("reversed", "Reversed")], default="none", required=True, copy=False)
    reversal_move_id = fields.Many2one("account.move", ondelete="restrict", copy=False)
    resolution_actor_id = fields.Many2one("res.users", ondelete="restrict", copy=False)
    resolved_at = fields.Datetime(copy=False)
    _unique_reversal = models.Constraint("UNIQUE(reversal_move_id)", "Reversal already linked.")

    def _native_cancel_valid(self):
        self.ensure_one()
        payment = self.payment_id
        return bool(payment and payment.company_id == self.company_id
                    and payment.partner_id == self.partner_snapshot_id
                    and payment.state == "canceled" and payment.move_id
                    and payment.move_id.company_id == self.company_id
                    and payment.move_id.state == "cancel"
                    and not payment.move_id.reversal_move_ids.filtered(lambda m: m.state != "cancel"))

    def _resolution_valid(self):
        self.ensure_one()
        if not self.payment_id:
            return self.resolution == "none"
        if self.resolution == "cancelled":
            return self._native_cancel_valid()
        if self.resolution == "reversed":
            return self.env["matjari.voucher.request"]._matches_native_reversal(self, self.reversal_move_id)
        return False

    def _payment_status(self):
        self.ensure_one()
        if self.resolution != "none":
            return self.resolution if self._resolution_valid() else "needs_review"
        return super()._payment_status()

from odoo import api, fields, models, _
from odoo.exceptions import AccessError, ValidationError
from odoo.addons.matjari_merchant_accounts.models.merchant import record_id


class Company(models.Model):
    _inherit = "res.company"

    matjari_voucher_reviewer_ids = fields.Many2many(
        "res.users", "matjari_voucher_company_reviewer_rel", "company_id", "user_id",
        string="Voucher reviewers", groups="base.group_system",
        help="Existing appointed merchant managers allowed to review vouchers, without accounting authority.")

    matjari_voucher_posting_enabled = fields.Boolean(
        string="Enable voucher payment posting",
        default=False, groups="base.group_system",
        help="Pilot only: allow accountants to record verified payments through voucher requests.")


class VoucherPosting(models.Model):
    _inherit = "matjari.voucher.request"

    posting_actor_id = fields.Many2one("res.users", ondelete="restrict", copy=False)
    posted_at = fields.Datetime(copy=False)

    @api.model
    def _posting_request(self, voucher_id, company_id, lock=False):
        side, voucher = self._get(voucher_id, company_id, lock=lock)
        if side != "merchant":
            raise AccessError(_("Merchant accountant required."))
        self._require_finance()
        if voucher.state != "accepted" or voucher.payment_id:
            raise ValidationError(_("Only an accepted, unlinked request can be posted."))
        if voucher.cancellation_state in ("pending", "agreed", "resolved"):
            raise ValidationError(_("Resolve the cancellation request first."))
        self._require_active(voucher.account_id)
        self._require_contact(voucher.account_id, voucher.partner_snapshot_id)
        return voucher

    @api.model
    def _native_env(self, voucher):
        # No sudo for creating or posting accounting records.
        return self.with_context({}, allowed_company_ids=[voucher.company_id.id]).with_company(voucher.company_id).env

    def _eligible_lines(self, voucher):
        env = self._native_env(voucher)
        journal_types = {"cash": ["cash"], "bank": ["bank"], "other": ["cash", "bank"]}
        direction = "inbound" if voucher.kind == "receipt" else "outbound"
        journals = env["account.journal"].search([
            ("company_id", "=", voucher.company_id.id),
            ("type", "in", journal_types[voucher.method]),
            ("active", "=", True),
        ])
        return journals.filtered(
            lambda j: (j.currency_id or j.company_id.currency_id) == voucher.currency_id
        ).mapped(direction + "_payment_method_line_ids").filtered(
            lambda line: line.code == "manual" and line.payment_account_id
        )

    @api.model
    def _posting_options(self, voucher_id, company_id):
        voucher = self._posting_request(voucher_id, company_id)
        return self._posting_choices(voucher)

    def _posting_choices(self, voucher):
        return {"revision": voucher.revision, "posting_enabled": voucher.company_id.matjari_voucher_posting_enabled, "rows": [
            {"journal_id": line.journal_id.id, "journal": line.journal_id.name,
             "method_line_id": line.id, "method": line.name}
            for line in self._eligible_lines(voucher)]}

    @api.model
    def _payment_candidates(self, voucher_id, company_id):
        voucher = self._posting_request(voucher_id, company_id)
        return self._find_payment_candidates(voucher)

    def _find_payment_candidates(self, voucher):
        payments = self._native_env(voucher)["account.payment"].search([
            ("company_id", "=", voucher.company_id.id),
            ("partner_id", "=", voucher.partner_snapshot_id.id),
            ("partner_type", "=", "customer"),
            ("payment_type", "=", "inbound" if voucher.kind == "receipt" else "outbound"),
            ("currency_id", "=", voucher.currency_id.id),
            ("date", "=", voucher.payment_date),
            ("state", "not in", ["canceled", "rejected"]),
        ], limit=101)
        matched = payments.filtered(lambda p: voucher.currency_id.compare_amounts(p.amount, voucher.amount) == 0)
        linked = self._records().search([("payment_id", "in", matched.ids)]).mapped("payment_id").ids
        return {"rows": [{"id": p.id, "name": p.name or "", "state": p.state,
                          "already_linked": p.id in linked,
                          "matches": (voucher._matches_payment(p.sudo().with_context({}))
                                      and not p.move_id.reversal_move_ids.filtered(lambda m: m.state != "cancel"))}
                         for p in matched[:100]], "truncated": len(payments) > 100}

    @api.model
    def _post_payment(self, voucher_id, revision, company_id, method_line_id, confirmed):
        # Deliberately not a bank initiation API: record independently verified money only.
        if confirmed is not True:
            raise ValidationError(_("Explicit confirmation of actual payment is required."))
        voucher = self._posting_request(voucher_id, company_id, lock=True)
        voucher._check_revision(revision)
        if not voucher.company_id.matjari_voucher_posting_enabled:
            raise AccessError(_("Voucher payment posting is disabled for this company."))
        method_line_id = record_id(method_line_id)
        line = self._eligible_lines(voucher).filtered(lambda l: l.id == method_line_id)
        if not line:
            raise ValidationError(_("Select an eligible manual payment method with a configured account."))
        if voucher.method == "bank" and not voucher.reference:
            raise ValidationError(_("Bank reference required before posting."))
        candidates = self._payment_candidates(voucher.id, company_id)
        if candidates["rows"] or candidates["truncated"]:
            raise ValidationError(_("Possible duplicate native payments exist. Review and link an existing payment instead."))
        env = self._native_env(voucher)
        # Prevent duplicate bank references even when amount/date differs. Company-wide,
        # scoped to this exact partner and direction, never search other tenants.
        direction = "inbound" if voucher.kind == "receipt" else "outbound"
        if voucher.reference and env["account.payment"].search_count([
                ("company_id", "=", voucher.company_id.id),
                ("partner_id", "=", voucher.partner_snapshot_id.id),
                ("payment_type", "=", direction),
                ("payment_reference", "=", voucher.reference),
                ("state", "not in", ["canceled", "rejected"])]):
            raise ValidationError(_("A payment with this reference already exists."))
        payment = env["account.payment"].create({
            "company_id": voucher.company_id.id,
            "partner_id": voucher.partner_snapshot_id.id,
            "partner_type": "customer",
            "payment_type": direction,
            "amount": voucher.amount,
            "currency_id": voucher.currency_id.id,
            "date": voucher.payment_date,
            "journal_id": line.journal_id.id,
            "payment_method_line_id": line.id,
            "memo": "Matjari voucher %s" % voucher.id,
            "payment_reference": voucher.reference or False,
        })
        if (not payment.outstanding_account_id or not payment.destination_account_id
                or payment.destination_account_id.account_type != "asset_receivable"
                or payment.payment_method_line_id != line):
            raise ValidationError(_("Native payment configuration is incomplete."))
        payment.action_post()
        if not voucher._matches_payment(payment.sudo().with_context({})):
            raise ValidationError(_("Native posting did not produce a matching posted accounting entry."))
        voucher.write({"payment_id": payment.id, "posting_actor_id": self.env.uid,
                       "posted_at": fields.Datetime.now(), "revision": voucher.revision + 1})
        voucher._event(self.env.uid, "merchant", "post_payment")
        return voucher._summary()

    @api.model
    def _approval_request(self, voucher_id, company_id, lock=False):
        side, voucher = self._get(voucher_id, company_id, lock=lock)
        if side != "merchant":
            raise AccessError(_("Merchant accountant required."))
        self._require_finance()
        if (voucher.state != "pending" or voucher.proposer_side != "customer"
                or voucher.proposer_id.id == self.env.uid or voucher.payment_id):
            raise ValidationError(_("A pending customer proposal is required."))
        self._require_active(voucher.account_id)
        self._require_contact(voucher.account_id, voucher.partner_snapshot_id)
        return voucher

    @api.model
    def _approval_options(self, voucher_id, company_id):
        voucher = self._approval_request(voucher_id, company_id)
        return {"posting": self._posting_choices(voucher),
                "candidates": self._find_payment_candidates(voucher)}

    @api.model
    def _approve_and_record(self, voucher_id, revision, company_id, confirmed,
                            method_line_id=None, payment_id=None):
        """Accept and create native payment, or accept and link existing payment, atomically."""
        if confirmed is not True:
            raise ValidationError(_("Confirm that the money was actually received or paid."))
        if (method_line_id is None) == (payment_id is None):
            raise ValidationError(_("Choose exactly one native payment or payment method."))
        target = record_id(payment_id if payment_id is not None else method_line_id)
        # Roll back consent, events, mail, payment and move together even if a
        # server-side caller catches a validation error.
        with self.env.cr.savepoint():
            voucher = self._approval_request(voucher_id, company_id, lock=True)
            voucher._check_revision(revision)
            accepted = self._decide(voucher.id, revision, "accept", company_id)
            if payment_id is not None:
                return self._link_payment(voucher.id, accepted["revision"], target, company_id)
            return self._post_payment(voucher.id, accepted["revision"], company_id, target, True)

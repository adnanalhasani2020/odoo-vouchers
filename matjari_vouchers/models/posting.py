import math

from odoo import api, fields, models, _
from odoo.exceptions import AccessError, ValidationError
from odoo.addons.matjari_merchant_accounts.models.merchant import record_id


class Company(models.Model):
    _inherit = "res.company"

    matjari_voucher_reviewer_ids = fields.Many2many(
        "res.users", "matjari_voucher_company_reviewer_rel", "company_id", "user_id",
        string="Voucher reviewers", groups="base.group_system",
        help="Existing appointed merchant managers allowed to review vouchers, without accounting authority.")

    matjari_voucher_foreign_currency_enabled = fields.Boolean(
        string="Enable foreign-currency vouchers", default=False, groups="base.group_system",
        help="Pilot: native foreign-currency payments and same-currency invoice reconciliation.")
    
    matjari_voucher_posting_enabled = fields.Boolean(
        string="Enable voucher payment posting",
        default=False, groups="base.group_system",
        help="Pilot only: allow accountants to record verified payments through voucher requests.")


class VoucherPosting(models.Model):
    _inherit = "matjari.voucher.request"

    posting_actor_id = fields.Many2one("res.users", ondelete="restrict", copy=False)
    posted_at = fields.Datetime(copy=False)
    approval_source_revision = fields.Integer(copy=False)
    approval_method_line_id = fields.Many2one("account.payment.method.line", ondelete="restrict", copy=False)
    approval_existing_payment_id = fields.Many2one("account.payment", ondelete="restrict", copy=False)

    @api.model
    def _native_env(self, voucher):
        # No sudo for creating or posting accounting records.
        return self.with_context({}, allowed_company_ids=[voucher.company_id.id]).with_company(voucher.company_id).env

    @api.model
    def _check_foreign_currency(self, voucher, require_rate=False):
        company, currency = voucher.company_id, voucher.currency_id
        if currency == company.currency_id:
            return
        if not company.matjari_voucher_foreign_currency_enabled or not currency.active:
            raise ValidationError(_("Foreign-currency voucher operations are disabled."))
        if require_rate:
            # Odoo may fall back to a future rate or 1.0 when no historic
            # rate exists. Do not create a financial entry on that fallback.
            rate, rate_date = currency._get_rates(company, voucher.payment_date)[currency.id]
            if not rate_date or rate_date > voucher.payment_date or not math.isfinite(rate) or rate <= 0:
                raise ValidationError(_("Configure a valid native historical exchange rate before posting."))

    def _eligible_lines(self, voucher):
        self._check_foreign_currency(voucher)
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

    def _posting_choices(self, voucher):
        return {"revision": voucher.revision, "posting_enabled": voucher.company_id.matjari_voucher_posting_enabled, "rows": [
            {"journal_id": line.journal_id.id, "journal": line.journal_id.name,
             "method_line_id": line.id, "method": line.name}
            for line in self._eligible_lines(voucher)]}

    def _find_payment_candidates(self, voucher):
        payments = self._native_env(voucher)["account.payment"].search([
            ("company_id", "=", voucher.company_id.id),
            ("partner_id", "=", voucher.partner_snapshot_id.id),
            ("partner_type", "=", voucher._payment_partner_type()),
            ("payment_type", "=", "inbound" if voucher.kind == "receipt" else "outbound"),
            ("currency_id", "=", voucher.currency_id.id),
            ("date", "=", voucher.payment_date),
            ("state", "not in", ["canceled", "rejected"]),
        ], limit=101)
        matched = payments.filtered(lambda p: voucher.currency_id.compare_amounts(p.amount, voucher.amount) == 0)
        linked = self._native_payment_claimed_ids(matched.ids)
        return {"rows": [{"id": p.id, "name": p.name or "", "state": p.state,
                          "already_linked": p.id in linked,
                          "matches": (voucher._matches_payment(p.sudo().with_context({}))
                                      and not p.move_id.reversal_move_ids.filtered(lambda m: m.state != "cancel")
                                      and (voucher.method != "bank" or bool(voucher.reference and p.payment_reference == voucher.reference)))}
                         for p in matched[:100]], "truncated": len(payments) > 100}

    @api.model
    def _record_new_payment(self, voucher, method_line_id):
        # Internal worker of the unified approval transaction.
        self._require_finance()
        if voucher.state != "confirmed" or voucher.payment_id:
            raise ValidationError(_("An unrecorded confirmed request is required."))
        payment = self._create_native_payment(voucher, method_line_id, "Matjari voucher %s" % voucher.id)
        voucher.write({"payment_id": payment.id, "state": "accepted", "posting_actor_id": self.env.uid,
                       "posted_at": fields.Datetime.now(), "revision": voucher.revision + 1})
        voucher._event(self.env.uid, "merchant", "post_payment")
        return voucher._summary()

    @api.model
    def _create_native_payment(self, voucher, method_line_id, memo):
        self._require_finance()
        if not voucher.company_id.matjari_voucher_posting_enabled:
            raise AccessError(_("Voucher payment posting is disabled for this company."))
        self._check_foreign_currency(voucher, require_rate=True)
        method_line_id = record_id(method_line_id)
        line = self._eligible_lines(voucher).filtered(lambda l: l.id == method_line_id)
        if not line:
            raise ValidationError(_("Select an eligible manual payment method with a configured account."))
        if voucher.method == "bank" and not voucher.reference:
            raise ValidationError(_("Bank reference required before posting."))
        candidates = self._find_payment_candidates(voucher)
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
            "partner_type": voucher._payment_partner_type(),
            "payment_type": direction,
            "amount": voucher.amount,
            "currency_id": voucher.currency_id.id,
            "date": voucher.payment_date,
            "journal_id": line.journal_id.id,
            "payment_method_line_id": line.id,
            "memo": memo,
            "payment_reference": voucher.reference or False,
        })
        if (not payment.outstanding_account_id or not payment.destination_account_id
                or payment.destination_account_id.account_type != ("asset_receivable" if voucher._payment_partner_type() == "customer" else "liability_payable")
                or payment.payment_method_line_id != line):
            raise ValidationError(_("Native payment configuration is incomplete."))
        payment.action_post()
        if not voucher._matches_payment(payment.sudo().with_context({})):
            raise ValidationError(_("Native posting did not produce a matching posted accounting entry."))
        return payment

    @api.model
    def _approval_request(self, voucher_id, company_id, lock=False):
        side, voucher = self._get(voucher_id, company_id, lock=lock)
        if side != "merchant":
            raise AccessError(_("Merchant accountant required."))
        self._require_finance()
        pending_customer = (voucher.state == "pending" and voucher.proposer_side == "customer"
                            and voucher.proposer_id.id != self.env.uid)
        if (not (pending_customer or voucher.state == "confirmed") or voucher.payment_id
                or voucher.cancellation_state in ("pending", "agreed", "resolved")):
            raise ValidationError(_("A customer proposal or confirmed request awaiting accounting is required."))
        self._require_active(voucher.account_id)
        self._require_contact(voucher.account_id, voucher.partner_snapshot_id)
        self._check_foreign_currency(voucher)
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
            side, voucher = self._get(voucher_id, company_id, lock=True)
            if side != "merchant":
                raise AccessError(_("Merchant accountant required."))
            self._require_finance()
            if (voucher.state == "accepted" and voucher._payment_status() == "linked"
                    and voucher.posting_actor_id.id == self.env.uid
                    and type(revision) is int and voucher.approval_source_revision == revision
                    and ((payment_id is not None and voucher.approval_existing_payment_id.id == target)
                         or (method_line_id is not None and voucher.approval_method_line_id.id == target))):
                return voucher._summary()
            voucher = self._approval_request(voucher_id, company_id, lock=True)
            voucher._check_revision(revision)
            if voucher.state == "pending":
                voucher.write({"state": "confirmed", "revision": voucher.revision + 1})
                voucher._event(self.env.uid, "merchant", "approve_for_record", notify=False)
            if payment_id is not None:
                self._record_existing_payment(voucher, target)
            else:
                self._record_new_payment(voucher, target)
            voucher.write({"approval_source_revision": revision, "posting_actor_id": self.env.uid,
                           "approval_method_line_id": target if method_line_id is not None else False,
                           "approval_existing_payment_id": target if payment_id is not None else False})
            return voucher._summary()

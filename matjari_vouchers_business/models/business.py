import hashlib
import json
import re

from odoo import api, fields, models, _
from odoo.exceptions import AccessError, ValidationError
from odoo.addons.matjari_merchant_accounts.models.merchant import record_id
from odoo.addons.matjari_vouchers.models.voucher import clean_text


class Company(models.Model):
    _inherit = "res.company"

    matjari_business_voucher_lock_version = fields.Integer(default=0, copy=False, groups="base.group_system")
    matjari_business_voucher_company_ids = fields.Many2many(
        "res.company", "matjari_business_voucher_company_rel", "company_id", "counterparty_id",
        string="Business voucher counterparties", groups="base.group_system",
        help="Both companies must explicitly allow each other. No accounting access is shared.")


class VoucherClaims(models.Model):
    _inherit = "matjari.voucher.request"

    @api.model
    def _native_payment_claimed_ids(self, payment_ids):
        return super()._native_payment_claimed_ids(payment_ids) | set(
            self.env["matjari.business.voucher.side"].sudo().with_context({}).search(
                [("payment_id", "in", payment_ids)]).mapped("payment_id").ids)


class BusinessVoucher(models.Model):
    _name = "matjari.business.voucher"
    _description = "Bilateral business payment request"
    _order = "id desc"

    payer_id = fields.Many2one("res.company", required=True, ondelete="restrict", index=True)
    payee_id = fields.Many2one("res.company", required=True, ondelete="restrict", index=True)
    origin_id = fields.Many2one("res.company", required=True, ondelete="restrict")
    origin_actor_id = fields.Many2one("res.users", required=True, ondelete="restrict")
    proposer_id = fields.Many2one("res.company", ondelete="restrict", copy=False)
    proposer_actor_id = fields.Many2one("res.users", ondelete="restrict", copy=False)
    currency_id = fields.Many2one("res.currency", required=True, ondelete="restrict")
    amount = fields.Monetary(required=True)
    payment_date = fields.Date(required=True)
    method = fields.Selection([("cash", "Cash"), ("bank", "Bank"), ("other", "Other")], required=True)
    reference = fields.Char()
    note = fields.Text()
    state = fields.Selection([("pending", "Pending"), ("recipient_recorded", "Recipient recorded"),
                              ("accepted", "Both recorded"), ("rejected", "Rejected"),
                              ("withdrawn", "Withdrawn"), ("cancelled", "Cancelled")], default="pending", required=True, index=True)
    revision = fields.Integer(default=1, required=True)
    request_key = fields.Char(required=True, copy=False)
    request_digest = fields.Char(required=True, copy=False)
    side_ids = fields.One2many("matjari.business.voucher.side", "request_id")
    _unique_key = models.Constraint("UNIQUE(origin_id, request_key)", "Duplicate request key.")
    _distinct = models.Constraint("CHECK(payer_id != payee_id AND origin_id IN (payer_id, payee_id))",
                                  "Invalid business parties.")

    @api.model
    def _actor_company(self, company_id):
        company = self.env["matjari.merchant.account"].with_context({})._manager(record_id(company_id))
        self.env["matjari.voucher.request"]._require_finance()
        return company

    @api.model
    def _records(self):
        return self.sudo().with_context({})

    @api.model
    def _allowed_pair(self, company, other):
        if (not other or not company.active or not other.active or company == other
                or other not in company.matjari_business_voucher_company_ids
                or company not in other.matjari_business_voucher_company_ids):
            raise AccessError(_("Mutual company authorization required."))

    @api.model
    def _lock_pair(self, company, other):
        # Serialize distinct voucher requests for this company pair, not only
        # mutations of the same request. Updating a version forces stale
        # repeatable-read transactions to retry.
        for cid in sorted([company.id, other.id]):
            self.env.cr.execute("""
                UPDATE res_company
                   SET matjari_business_voucher_lock_version =
                       COALESCE(matjari_business_voucher_lock_version, 0) + 1
                 WHERE id = %s
            """, [cid])
        (company | other).invalidate_recordset()

    @api.model
    def _company_partner(self, company):
        partner = company.partner_id
        if (not partner or not partner.active or not partner.is_company
                or partner.commercial_partner_id != partner
                or partner.company_id):
            raise ValidationError(_("A shared, active, unambiguous company contact is required."))
        if self.env["res.company"].sudo().with_context({}, active_test=False).search_count(
                [("partner_id", "=", partner.id)], limit=2) != 1:
            raise ValidationError(_("Shared company identity is ambiguous."))
        return partner

    @api.model
    def _counterparties(self, company_id):
        company = self._actor_company(company_id)
        return [{"id": c.id, "name": c.name} for c in company.matjari_business_voucher_company_ids
                if c.active and c != company and company in c.matjari_business_voucher_company_ids]

    @api.model
    def _validate_shared_currency(self, payer, payee, currency):
        if payer.currency_id != payee.currency_id:
            raise ValidationError(_("Both companies must have the same accounting base currency in this pilot."))
        if not currency.active or (currency != payer.currency_id and
                not (payer.matjari_voucher_foreign_currency_enabled and payee.matjari_voucher_foreign_currency_enabled)):
            raise ValidationError(_("Both companies must enable the shared foreign currency workflow."))

    @api.model
    def _submit(self, company_id, counterparty_id, direction, request_key, currency_id,
                amount, payment_date, method, reference="", note=""):
        company = self._actor_company(company_id)
        other = self.env["res.company"].sudo().with_context({}).browse(record_id(counterparty_id)).exists()
        self._allowed_pair(company, other)
        self._lock_pair(company, other)
        self._allowed_pair(company, other)
        if direction not in ("pay", "receive"):
            raise ValidationError(_("Invalid payment direction."))
        if not isinstance(request_key, str) or not re.fullmatch(r"[A-Za-z0-9_-]{16,80}", request_key):
            raise ValidationError(_("Invalid retry key."))
        payer, payee = (company, other) if direction == "pay" else (other, company)
        payer_partner, payee_partner = self._company_partner(payer), self._company_partner(payee)
        if payer_partner == payee_partner:
            raise ValidationError(_("Distinct company contacts required."))
        service = self.env["matjari.voucher.request"]
        values = service._values("receipt", currency_id, amount, payment_date, method, reference, note)
        values.pop("kind")
        currency = self.env["res.currency"].sudo().browse(values["currency_id"])
        self._validate_shared_currency(payer, payee, currency)
        if method == "bank" and not values["reference"]:
            raise ValidationError(_("Bank reference required."))
        digest = hashlib.sha256(json.dumps(dict(values, payer=payer.id, payee=payee.id),
                                          sort_keys=True).encode()).hexdigest()
        previous = self._records().search([("origin_id", "=", company.id),
                                          ("request_key", "=", request_key)], limit=1)
        if previous:
            if previous.origin_actor_id.id != self.env.uid or previous.request_digest != digest:
                raise ValidationError(_("Retry key already used for different data."))
            return previous._summary(company)
        values["amount"] = float(values["amount"])
        row = self._records().create(dict(values, payer_id=payer.id, payee_id=payee.id,
            origin_id=company.id, origin_actor_id=self.env.uid, proposer_id=company.id, proposer_actor_id=self.env.uid, request_key=request_key, request_digest=digest))
        sides = self.env["matjari.business.voucher.side"].sudo().with_context({})
        sides.create([
            {"request_id": row.id, "company_id": payer.id, "kind": "disbursement",
             "partner_snapshot_id": payee_partner.id},
            {"request_id": row.id, "company_id": payee.id, "kind": "receipt",
             "partner_snapshot_id": payer_partner.id},
        ])
        row._event(company, self.env.uid, "submit")
        return row._summary(company)

    @api.model
    def _get(self, company_id, request_id, lock=False):
        company = self._actor_company(company_id)
        row = self._records().search([("id", "=", record_id(request_id)), "|",
                                       ("payer_id", "=", company.id), ("payee_id", "=", company.id)], limit=1)
        if not row:
            raise AccessError(_("Business voucher unavailable."))
        if lock:
            self.env.cr.execute("SELECT id FROM matjari_business_voucher WHERE id = %s FOR UPDATE", [row.id])
            row.invalidate_recordset()
            row.side_ids.invalidate_recordset()
        return company, row

    def _proposer(self):
        self.ensure_one()
        return self.proposer_id or self.origin_id

    def _proposer_actor(self):
        self.ensure_one()
        return self.proposer_actor_id or self.origin_actor_id

    def _side(self, company):
        self.ensure_one()
        side = self.side_ids.filtered(lambda s: s.company_id == company)
        if len(side) != 1:
            raise ValidationError(_("Business voucher side unavailable."))
        return side

    def _event(self, company, actor_id, action, reason=""):
        self.ensure_one()
        self.env["matjari.business.voucher.event"].sudo().with_context({}).create({
            "request_id": self.id, "company_id": company.id, "actor_id": actor_id,
            "action": action, "reason": reason, "revision": self.revision, "state_after": self.state,
            "snapshot": {"amount": self.amount, "currency_id": self.currency_id.id,
                         "payment_date": fields.Date.to_string(self.payment_date), "method": self.method,
                         "reference": self.reference or "", "note": self.note or "", "proposer_id": self._proposer().id},
        })

    def _summary(self, company):
        self.ensure_one()
        own = self._side(company)
        other = self.side_ids - own
        own_status, other_status = own._payment_status(), other._payment_status()
        # The shared request is sudo-scoped, but native payment IDs and numbers
        # must still obey the actual accountant\'s native read permissions.
        service = self.env["matjari.voucher.request"].sudo(False).with_context({})
        visible = service._native_env(own)["account.payment"].search([
            ("id", "=", own.payment_id.id), ("company_id", "=", company.id)], limit=1) if own.payment_id else None
        return {"id": self.id, "payer_id": self.payer_id.id, "payer": self.payer_id.name,
                "payee_id": self.payee_id.id, "payee": self.payee_id.name,
                "origin_id": self.origin_id.id, "proposer_id": self._proposer().id, "state": self.state, "revision": self.revision,
                "amount": self.amount, "currency_id": self.currency_id.id, "currency": self.currency_id.name,
                "payment_date": fields.Date.to_string(self.payment_date), "method": self.method,
                "reference": self.reference or "", "note": self.note or "",
                "own_kind": own.kind, "own_payment_id": visible.id if visible else None,
                "own_payment_status": own_status,
                "other_payment_status": other_status,
                "accounting_status": "needs_review" if "needs_review" in (own_status, other_status) else (
                    "both_recorded" if own_status == other_status == "linked" else "incomplete"),
                "own_payment_number": visible.name if visible and own_status == "linked" else None}

    @api.model
    def _detail(self, company_id, request_id):
        company, row = self._get(company_id, request_id)
        return row._summary(company)

    @api.model
    def _list(self, company_id, before_id=None, state=None):
        company = self._actor_company(company_id)
        domain = ["|", ("payer_id", "=", company.id), ("payee_id", "=", company.id)]
        if before_id is not None:
            domain.append(("id", "<", record_id(before_id)))
        if state is not None:
            if state not in ("pending", "recipient_recorded", "accepted", "rejected", "withdrawn", "cancelled"):
                raise ValidationError(_("Invalid state."))
            domain.append(("state", "=", state))
        rows = self._records().search(domain, order="id desc", limit=51)
        return {"rows": [r._summary(company) for r in rows[:50]],
                "next_before_id": rows[49].id if len(rows) > 50 else None}

    @api.model
    def _history(self, company_id, request_id, before_id=None):
        company, row = self._get(company_id, request_id)
        domain = [("request_id", "=", row.id)]
        if before_id is not None:
            domain.append(("id", "<", record_id(before_id)))
        events = self.env["matjari.business.voucher.event"].sudo().with_context({}).search(
            domain, order="id desc", limit=51)
        return {"rows": [{"id": e.id, "company_id": e.company_id.id, "action": e.action,
                 "reason": e.reason or "", "revision": e.revision, "state": e.state_after, "snapshot": e.snapshot or {},
                 "date": fields.Datetime.to_string(e.create_date)} for e in events[:50]],
                "next_before_id": events[49].id if len(events) > 50 else None}

    def _check_revision(self, revision):
        if type(revision) is not int or revision != self.revision:
            raise ValidationError(_("Request changed. Refresh."))

    @api.model
    def _decide_without_payment(self, company_id, request_id, revision, action, reason=""):
        company, row = self._get(company_id, request_id, lock=True)
        row._check_revision(revision)
        if row.state != "pending" or any(row.side_ids.mapped("payment_id")):
            raise ValidationError(_("Recorded requests require accounting correction, not withdrawal."))
        reason = clean_text(reason, 1000)
        if action == "reject" and company != row._proposer() and self.env.uid != row._proposer_actor().id:
            if not reason:
                raise ValidationError(_("Rejection reason required."))
            state = "rejected"
        elif action == "withdraw" and company == row.origin_id:
            state = "withdrawn"
        else:
            raise AccessError(_("Decision unavailable."))
        row.write({"state": state, "revision": row.revision + 1})
        row._event(company, self.env.uid, action, reason)
        return row._summary(company)

    @api.model
    def _record_context(self, company_id, request_id, lock=False):
        company, row = self._get(company_id, request_id, lock)
        other = row.payee_id if company == row.payer_id else row.payer_id
        self._allowed_pair(company, other)
        if lock:
            self._lock_pair(company, other)
            self._allowed_pair(company, other)
        self._validate_shared_currency(row.payer_id, row.payee_id, row.currency_id)
        own = row._side(company)
        remote = row._side(other)
        if (own.partner_snapshot_id != self._company_partner(other)
                or remote.partner_snapshot_id != self._company_partner(company)
                or own.payment_id):
            raise ValidationError(_("Company identity or currency changed, or already recorded."))
        if row.cancellation_state in ("pending", "agreed", "resolved"):
            raise ValidationError(_("Resolve cancellation before recording."))
        if row.state == "pending" and company != row._proposer() and self.env.uid != row._proposer_actor().id:
            if remote.payment_id:
                raise ValidationError(_("Unexpected existing payment."))
        elif row.state == "recipient_recorded" and company == row._proposer():
            if remote._payment_status() != "linked" or remote.actor_id.id == self.env.uid:
                raise ValidationError(_("Separate authorized accountants and a valid first payment are required."))
        else:
            raise ValidationError(_("This company cannot record at the current stage."))
        return company, row, own

    @api.model
    def _options(self, company_id, request_id):
        company, row, own = self._record_context(company_id, request_id)
        service = self.env["matjari.voucher.request"].with_context({})
        return {"revision": row.revision, "posting": service._posting_choices(own),
                "candidates": service._find_payment_candidates(own)}

    @api.model
    def _approve_and_record(self, company_id, request_id, revision, confirmed, method_line_id=None, payment_id=None):
        if confirmed is not True or (method_line_id is None) == (payment_id is None):
            raise ValidationError(_("Confirm actual payment and choose exactly one native payment or journal method."))
        target = record_id(payment_id if payment_id is not None else method_line_id)
        with self.env.cr.savepoint():
            company, row = self._get(company_id, request_id, lock=True)
            own = row._side(company)
            if (row.state in ("recipient_recorded", "accepted") and own._payment_status() == "linked"
                    and own.actor_id.id == self.env.uid and type(revision) is int
                    and own.approval_source_revision == revision
                    and ((payment_id is not None and own.approval_existing_payment_id.id == target)
                         or (method_line_id is not None and own.approval_method_line_id.id == target))):
                return row._summary(company)
            company, row, own = self._record_context(company_id, request_id, lock=True)
            row._check_revision(revision)
            service = self.env["matjari.voucher.request"].with_context({})
            if payment_id is not None:
                payment = service._get_matching_native_payment(own, payment_id)
            else:
                payment = service._create_native_payment(own, method_line_id, "Matjari business voucher %s" % row.id)
            own.write({"payment_id": payment.id, "actor_id": self.env.uid, "recorded_at": fields.Datetime.now(),
                       "approval_source_revision": revision,
                       "approval_method_line_id": target if method_line_id is not None else False,
                       "approval_existing_payment_id": target if payment_id is not None else False})
            state = "accepted" if row.state == "recipient_recorded" else "recipient_recorded"
            row.write({"state": state, "revision": row.revision + 1})
            row._event(company, self.env.uid, "record")
            return row._summary(company)


class BusinessVoucherSide(models.Model):
    _name = "matjari.business.voucher.side"
    _description = "Company-specific native payment reference"

    request_id = fields.Many2one("matjari.business.voucher", required=True, ondelete="restrict", index=True)
    company_id = fields.Many2one("res.company", required=True, ondelete="restrict", index=True)
    partner_snapshot_id = fields.Many2one("res.partner", required=True, ondelete="restrict")
    kind = fields.Selection([("receipt", "Receipt"), ("disbursement", "Disbursement")], required=True)
    currency_id = fields.Many2one(related="request_id.currency_id")
    amount = fields.Monetary(related="request_id.amount", currency_field="currency_id")
    payment_date = fields.Date(related="request_id.payment_date")
    method = fields.Selection(related="request_id.method")
    reference = fields.Char(related="request_id.reference")
    revision = fields.Integer(related="request_id.revision")
    payment_id = fields.Many2one("account.payment", ondelete="restrict", copy=False, index=True)
    actor_id = fields.Many2one("res.users", ondelete="restrict", copy=False)
    recorded_at = fields.Datetime(copy=False)
    approval_source_revision = fields.Integer(copy=False)
    approval_method_line_id = fields.Many2one("account.payment.method.line", ondelete="restrict", copy=False)
    approval_existing_payment_id = fields.Many2one("account.payment", ondelete="restrict", copy=False)
    _unique_side = models.Constraint("UNIQUE(request_id, company_id)", "Duplicate company side.")
    _unique_payment = models.Constraint("UNIQUE(payment_id)", "Native payment already linked.")

    def _payment_partner_type(self):
        self.ensure_one()
        return "customer" if self.kind == "receipt" else "supplier"

    def _matches_payment(self, payment):
        self.ensure_one()
        row = self.request_id
        other = row.payer_id if self.kind == "receipt" else row.payee_id
        local = row.payee_id if self.kind == "receipt" else row.payer_id
        return (self.company_id == local and other.partner_id == self.partner_snapshot_id
                and self.env["matjari.voucher.request"]._matches_native_payment(self, payment))

    def _payment_status(self):
        self.ensure_one()
        if not self.payment_id:
            return "unlinked"
        payment = self.payment_id
        return "linked" if (self._matches_payment(payment)
             and not payment.move_id.reversal_move_ids.filtered(lambda m: m.state != "cancel")
             and (self.method != "bank" or (self.reference and payment.payment_reference == self.reference))) else "needs_review"


class BusinessVoucherEvent(models.Model):
    _name = "matjari.business.voucher.event"
    _description = "Business voucher audit event"
    _order = "id desc"

    request_id = fields.Many2one("matjari.business.voucher", required=True, ondelete="restrict", index=True)
    company_id = fields.Many2one("res.company", required=True, ondelete="restrict")
    actor_id = fields.Many2one("res.users", required=True, ondelete="restrict")
    action = fields.Char(required=True)
    reason = fields.Text()
    revision = fields.Integer(required=True)
    state_after = fields.Char(required=True)
    snapshot = fields.Json(default=dict)

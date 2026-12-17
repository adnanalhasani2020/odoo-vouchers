import base64
import binascii
import hashlib
import io
import json
import re
from decimal import Decimal, InvalidOperation

from PIL import Image, UnidentifiedImageError

from odoo import api, fields, models, _
from odoo.exceptions import AccessError, ValidationError
from odoo.addons.matjari_merchant_accounts.models.merchant import record_id


SIDES = [("customer", "Customer"), ("merchant", "Merchant")]
KINDS = [("receipt", "Receipt"), ("disbursement", "Disbursement")]
STATES = [("pending", "Pending review"), ("confirmed", "Awaiting accounting"), ("accepted", "Approved and recorded"),
          ("rejected", "Rejected"), ("withdrawn", "Withdrawn"), ("cancelled", "Cancelled by agreement")]
METHODS = [("cash", "Cash"), ("bank", "Bank transfer"), ("other", "Other")]


def clean_text(value, limit):
    if not isinstance(value, str) or len(value) > limit or "\x00" in value:
        raise ValidationError(_("Invalid text."))
    return value.strip()


def positive_amount(value, rounding):
    # Decimal string input avoids accepting NaN, booleans or binary float ambiguity.
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,12}(?:\.[0-9]{1,6})?", value):
        raise ValidationError(_("Use a positive decimal amount string."))
    try:
        amount = Decimal(value)
        step = Decimal(str(rounding))
        if amount <= 0 or step <= 0 or amount % step != 0 or Decimal(str(float(amount))) != amount:
            raise ValidationError(_("Amount must match the currency rounding."))
    except InvalidOperation:
        raise ValidationError(_("Invalid amount."))
    return format(amount.normalize(), "f")


def validate_proof_image(data):
    if not isinstance(data, str) or not data or len(data) > 2796204:
        raise ValidationError(_("Image proof must be at most 2 MiB."))
    try:
        raw = base64.b64decode(data, validate=True)
    except (ValueError, binascii.Error):
        raise ValidationError(_("Invalid image encoding."))
    if not raw or len(raw) > 2 * 1024 * 1024:
        raise ValidationError(_("Image proof must be at most 2 MiB."))
    try:
        with Image.open(io.BytesIO(raw)) as im:
            if (im.format not in ("JPEG", "PNG") or im.width * im.height > 12000000
                    or getattr(im, "is_animated", False)):
                raise ValidationError(_("Use a single JPEG or PNG image up to 12 megapixels."))
            mime = "image/jpeg" if im.format == "JPEG" else "image/png"
            im.verify()
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, SyntaxError, ValueError):
        raise ValidationError(_("Invalid or unsupported image."))
    return raw, mime, hashlib.sha256(raw).hexdigest()


class Voucher(models.Model):
    _name = "matjari.voucher.request"
    _description = "Voucher request (not an accounting entry)"
    _order = "id desc"

    account_id = fields.Many2one("matjari.merchant.account", required=True, index=True, ondelete="restrict")
    company_id = fields.Many2one(related="account_id.company_id", store=True, index=True)
    customer_id = fields.Many2one(related="account_id.user_id", store=True, index=True)
    origin = fields.Selection(SIDES, required=True)
    proposer_side = fields.Selection(SIDES, required=True)
    proposer_id = fields.Many2one("res.users", required=True, ondelete="restrict")
    kind = fields.Selection(KINDS, required=True)
    currency_id = fields.Many2one("res.currency", required=True, ondelete="restrict")
    amount = fields.Monetary(required=True)
    payment_date = fields.Date(required=True)
    method = fields.Selection(METHODS, required=True)
    reference = fields.Char()
    note = fields.Text()
    state = fields.Selection(STATES, required=True, default="pending", index=True)
    revision = fields.Integer(default=1, required=True)
    request_key = fields.Char(required=True, copy=False)
    request_digest = fields.Char(required=True, copy=False)
    partner_snapshot_id = fields.Many2one("res.partner", required=True, ondelete="restrict")
    payment_id = fields.Many2one("account.payment", ondelete="restrict", copy=False, index=True)
    _unique_retry = models.Constraint("UNIQUE(account_id, origin, request_key)", "Duplicate request key.")
    _unique_payment = models.Constraint("UNIQUE(payment_id)", "Payment already linked to a voucher.")
    _accepted_requires_payment = models.Constraint("CHECK(state != 'accepted' OR payment_id IS NOT NULL)", "Approved requests require a native payment.")

    @api.model
    def _records(self):
        return self.sudo().with_context({})

    @api.model
    def _party_domain(self, company_id):
        service = self.env["matjari.merchant.account"].with_context({})
        if company_id is None:
            return "customer", [("user_id", "=", service._customer().id)]
        company = service._manager(company_id)
        if (not self.env.user.has_group("account.group_account_manager")
                and self.env.uid not in company.matjari_voucher_reviewer_ids.ids):
            raise AccessError(_("Authorized voucher reviewer required."))
        return "merchant", [("company_id", "=", company.id)]

    @api.model
    def _require_finance(self):
        if not self.env.user.has_group("account.group_account_manager"):
            raise AccessError(_("Merchant accountant required."))

    @api.model
    def _relationship(self, account_id, company_id, lock=False):
        side, domain = self._party_domain(company_id)
        account = self.env["matjari.merchant.account"].sudo().with_context({}).search(
            domain + [("id", "=", record_id(account_id))], limit=1)
        if not account or (side == "merchant" and account.user_id.id == self.env.uid):
            raise AccessError(_("Relationship unavailable."))
        if lock:
            account._lock()
        return side, account

    @api.model
    def _require_active(self, account):
        active = self.env["matjari.merchant.account"].with_context({})._active_relationship(
            account.user_id, account.company_id)
        if active.id != account.id:
            raise AccessError(_("Active verified relationship required."))

    @api.model
    def _require_contact(self, account, snapshot=None):
        partner = account.partner_id
        if (not partner or not partner.active or partner.parent_id or partner.child_ids
                or partner.is_company or (snapshot and partner != snapshot)):
            raise AccessError(_("Unambiguous individual customer contact required."))
        if self.env["res.company"].sudo().with_context({}, active_test=False).search_count(
                [("partner_id", "=", partner.id)], limit=1):
            raise AccessError(_("Company contacts require the business voucher workflow."))
        if self.env["res.users"].sudo().with_context({}, active_test=False).search_count(
                [("partner_id", "=", partner.id)], limit=2) != 1:
            raise AccessError(_("Shared customer contact is not supported."))
        return partner

    @api.model
    def _values(self, kind, currency_id, amount, payment_date, method, reference="", note=""):
        if not isinstance(kind, str) or kind not in dict(KINDS) or not isinstance(method, str) or method not in dict(METHODS):
            raise ValidationError(_("Invalid voucher type or method."))
        currency = self.env["res.currency"].sudo().with_context({}).browse(record_id(currency_id)).exists()
        if not currency or not currency.active:
            raise ValidationError(_("Currency unavailable."))
        if not isinstance(payment_date, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", payment_date):
            raise ValidationError(_("Invalid payment date."))
        try:
            date = fields.Date.to_date(payment_date)
        except (TypeError, ValueError):
            raise ValidationError(_("Invalid payment date."))
        if date > fields.Date.today():
            raise ValidationError(_("Payment date cannot be in the future."))
        canonical = positive_amount(amount, currency.rounding)
        return {"kind": kind, "currency_id": currency.id, "amount": canonical,
                "payment_date": payment_date, "method": method,
                "reference": clean_text(reference, 120), "note": clean_text(note, 1000)}

    def _payment_status(self):
        self.ensure_one()
        if not self.payment_id:
            return "unlinked"
        if self.state == "cancelled" and self.payment_id.state == "canceled" and self.payment_id.move_id.state == "cancel":
            return "cancelled"
        return "linked" if self._matches_payment(self.payment_id) else "needs_review"

    def _summary(self):
        self.ensure_one()
        return {"id": self.id, "account_id": self.account_id.id, "company_id": self.company_id.id,
                "merchant": self.company_id.name, "customer": self.customer_id.name, "origin": self.origin, "proposer_side": self.proposer_side,
                "kind": self.kind, "currency_id": self.currency_id.id, "currency": self.currency_id.name,
                "amount": self.amount, "payment_date": fields.Date.to_string(self.payment_date),
                "method": self.method, "reference": self.reference or "", "note": self.note or "",
                "state": self.state, "revision": self.revision,
                "payment_status": self._payment_status(), "payment_id": self.payment_id.id or None,
                "native_payment_number": (self.payment_id.name or None) if self.payment_id and self._payment_status() in ("linked", "cancelled", "reversed") else None,
                "created_at": fields.Datetime.to_string(self.create_date)}

    def _event(self, actor_id, side, action, reason="", notify=True):
        self.ensure_one()
        snapshot = self._summary()
        self.env["matjari.voucher.event"].sudo().with_context({}).create({
            "voucher_id": self.id, "actor_id": actor_id, "actor_side": side,
            "action": action, "revision": self.revision, "reason": reason,
            "snapshot": json.dumps(snapshot, ensure_ascii=False, sort_keys=True)})
        if notify:
            self._notify_parties(actor_id, side)

    def _notify_parties(self, actor_id, side):
        self.ensure_one()
        if not self.company_id.matjari_notify_accounts:
            return
        if side == "customer":
            recipients = self.company_id.matjari_account_manager_ids.filtered(
                lambda u: u.active and u._is_internal() and self.company_id in u.company_ids
                and (u.with_user(u).has_group("account.group_account_manager")
                     or u in self.company_id.matjari_voucher_reviewer_ids))
        else:
            recipients = self.customer_id.filtered("active")
        partners = recipients.filtered(lambda u: u.id != actor_id).partner_id
        if partners:
            self.env["mail.thread"].sudo().with_context({}, mail_notify_force_send=False).message_notify(
                partner_ids=partners.ids, subject=_("Voucher request update"),
                body=_("A voucher request was updated. Open the platform to review it."))

    @api.model
    def _currencies(self, account_id, company_id=None):
        _, account = self._relationship(account_id, company_id)
        self._require_active(account)
        currencies = self.env["res.currency"].sudo().with_context({}).search(
            [("active", "=", True)], order="name")
        return {"company_currency_id": account.company_id.currency_id.id,
                "rows": [{"id": c.id, "code": c.name, "rounding": c.rounding} for c in currencies]}

    @api.model
    def _submit(self, account_id, request_key, kind, currency_id, amount, payment_date,
                method, reference="", note="", company_id=None):
        side, account = self._relationship(account_id, company_id, lock=True)
        if not isinstance(request_key, str) or not re.fullmatch(r"[A-Za-z0-9_-]{16,80}", request_key):
            raise ValidationError(_("Invalid retry key."))
        values = self._values(kind, currency_id, amount, payment_date, method, reference, note)
        digest = hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()
        records = self._records()
        existing = records.search([("account_id", "=", account.id), ("origin", "=", side),
                                   ("request_key", "=", request_key)], limit=1)
        if existing:
            if existing.request_digest != digest:
                raise ValidationError(_("Retry key already used for different data."))
            return existing._summary()
        self._require_active(account)
        partner = self._require_contact(account)
        values["amount"] = float(values["amount"])
        voucher = records.create(dict(values, account_id=account.id, origin=side,
                                      proposer_side=side, proposer_id=self.env.uid,
                                      request_key=request_key, request_digest=digest,
                                      partner_snapshot_id=partner.id))
        voucher._event(self.env.uid, side, "submit")
        return voucher._summary()

    @api.model
    def _submission_status(self, account_id, request_key, company_id=None, original_id=None):
        """Read an existing submission without revalidating mutable draft settings."""
        side, account = self._relationship(account_id, company_id)
        if not isinstance(request_key, str) or not re.fullmatch(r"[A-Za-z0-9_-]{16,80}", request_key):
            raise ValidationError(_("Invalid retry key."))
        original_id = record_id(original_id) if original_id is not None else False
        voucher = self._records().search([
            ("account_id", "=", account.id), ("origin", "=", side),
            ("request_key", "=", request_key)], limit=1)
        if not voucher:
            return {"found": False, "voucher": None}
        if (voucher.replaces_id.id or False) != original_id:
            raise ValidationError(_("Retry key belongs to another submission."))
        return {"found": True, "voucher": voucher._summary()}

    @api.model
    def _get(self, voucher_id, company_id=None, lock=False):
        side, domain = self._party_domain(company_id)
        voucher = self._records().search(
            [("id", "=", record_id(voucher_id))] +
            [("account_id." + key, op, value) for key, op, value in domain], limit=1)
        if not voucher or (side == "merchant" and voucher.customer_id.id == self.env.uid):
            raise AccessError(_("Voucher unavailable."))
        if lock:
            voucher.account_id._lock()
            self.env.cr.execute("SELECT id FROM matjari_voucher_request WHERE id = %s FOR UPDATE", [voucher.id])
            voucher.invalidate_recordset()
        return side, voucher

    @api.model
    def _inbox_domain(self, company_id=None, account_id=None, state=None, kind=None,
                      direction=None, cancellation_state=None, query=""):
        side, domain = self._party_domain(company_id)
        domain = [("account_id." + key, op, value) for key, op, value in domain]
        if side == "merchant":
            domain.append(("customer_id", "!=", self.env.uid))
        if account_id is not None:
            domain.append(("account_id", "=", record_id(account_id)))
        if state is not None:
            if not isinstance(state, str) or state not in dict(STATES):
                raise ValidationError(_("Invalid state."))
            domain.append(("state", "=", state))
        if kind is not None:
            if not isinstance(kind, str) or kind not in dict(KINDS):
                raise ValidationError(_("Invalid kind."))
            domain.append(("kind", "=", kind))
        if direction is not None:
            if direction not in ("incoming", "outgoing"):
                raise ValidationError(_("Invalid direction."))
            domain.append(("origin", "=" if direction == "outgoing" else "!=", side))
        if cancellation_state is not None:
            if cancellation_state not in ("none", "pending", "rejected", "agreed", "resolved", "withdrawn"):
                raise ValidationError(_("Invalid cancellation state."))
            domain.append(("cancellation_state", "=", cancellation_state))
        query = clean_text(query, 120)
        if query:
            domain.append(("reference", "ilike", query))
        return side, domain

    @api.model
    def _list_requests(self, company_id=None, account_id=None, state=None, before_id=None,
                       kind=None, direction=None, cancellation_state=None, query=""):
        side, domain = self._inbox_domain(company_id, account_id, state, kind, direction, cancellation_state, query)
        if before_id is not None:
            domain.append(("id", "<", record_id(before_id)))
        records = self._records().search(domain, order="id desc", limit=51)
        rows = []
        for voucher in records[:50]:
            data = voucher._summary()
            data["awaiting_my_review"] = voucher.state == "pending" and voucher.proposer_side != side
            data["awaiting_accounting"] = voucher.state == "confirmed" or (voucher.state == "pending" and voucher.proposer_side == "customer")
            data["awaiting_my_cancellation_decision"] = (
                voucher.cancellation_state == "pending" and voucher.cancellation_side != side)
            rows.append(data)
        return {"rows": rows, "next_before_id": records[49].id if len(records) > 50 else None}

    @api.model
    def _counts(self, company_id=None, account_id=None):
        side, domain = self._inbox_domain(company_id, account_id)
        records = self._records()
        counts = {key: 0 for key, _label in STATES}
        for state, count in records._read_group(domain, ["state"], ["__count"]):
            counts[state] = count
        return {"states": counts, "total": sum(counts.values()),
                "awaiting_my_review": records.search_count(domain + [
                    ("state", "=", "pending"), ("proposer_side", "!=", side)]),
                "awaiting_accounting": records.search_count(domain + [("state", "=", "confirmed")]),
                "awaiting_my_cancellation_decision": records.search_count(domain + [
                    ("cancellation_state", "=", "pending"), ("cancellation_side", "!=", side)])}

    @api.model
    def _detail(self, voucher_id, company_id=None):
        _, voucher = self._get(voucher_id, company_id)
        return voucher._summary()

    @api.model
    def _history(self, voucher_id, company_id=None, before_id=None):
        _, voucher = self._get(voucher_id, company_id)
        domain = [("voucher_id", "=", voucher.id)]
        if before_id is not None:
            domain.append(("id", "<", record_id(before_id)))
        events = self.env["matjari.voucher.event"].sudo().with_context({}).search(
            domain, order="id desc", limit=51)
        return {"rows": [{"id": e.id, "side": e.actor_side, "action": e.action,
                          "revision": e.revision, "reason": e.reason or "",
                          "date": fields.Datetime.to_string(e.create_date),
                          "snapshot": json.loads(e.snapshot)} for e in events[:50]],
                "next_before_id": events[49].id if len(events) > 50 else None}

    def _check_revision(self, revision):
        self.ensure_one()
        if type(revision) is not int or revision != self.revision:
            raise ValidationError(_("Request changed. Refresh before responding."))

    @api.model
    def _decide(self, voucher_id, revision, action, company_id=None, reason="", proposal=None):
        side, voucher = self._get(voucher_id, company_id, lock=True)
        voucher._check_revision(revision)
        reason = clean_text(reason, 1000)
        if voucher.state != "pending":
            raise ValidationError(_("Request is no longer pending."))
        if action == "withdraw":
            if side != voucher.origin or proposal is not None:
                raise AccessError(_("Only the initiating side can withdraw."))
            updates = {"state": "withdrawn"}
        else:
            if side == voucher.proposer_side or self.env.uid == voucher.proposer_id.id:
                raise AccessError(_("The other party must respond."))
            if action == "accept":
                self._require_active(voucher.account_id)
                self._require_contact(voucher.account_id, voucher.partner_snapshot_id)
                if proposal is not None:
                    raise ValidationError(_("Customer contact changed or invalid proposal."))
                if side != "customer":
                    raise AccessError(_("Use approve and record to approve a financial request."))
                updates = {"state": "confirmed"}
            elif action == "reject":
                if not reason or proposal is not None:
                    raise ValidationError(_("Rejection reason required."))
                updates = {"state": "rejected"}
            elif action == "counter":
                self._require_active(voucher.account_id)
                self._require_contact(voucher.account_id, voucher.partner_snapshot_id)
                if not reason or not isinstance(proposal, dict) or set(proposal) != {
                        "currency_id", "amount", "payment_date", "method", "reference", "note"}:
                    raise ValidationError(_("Complete counterproposal and reason required."))
                updates = self._values(voucher.kind, **proposal)
                updates["amount"] = float(updates["amount"])
                updates.update(proposer_side=side, proposer_id=self.env.uid)
            else:
                raise ValidationError(_("Invalid action."))
        updates["revision"] = voucher.revision + 1
        voucher.write(updates)
        voucher._event(self.env.uid, side, action, reason)
        return voucher._summary()

    @api.model
    def _attach_proof(self, voucher_id, revision, data, company_id=None):
        side, voucher = self._get(voucher_id, company_id, lock=True)
        voucher._check_revision(revision)
        if voucher.state != "pending" or side != voucher.proposer_side:
            raise AccessError(_("Only the proposing side may add proof before review."))
        self._require_active(voucher.account_id)
        self._require_contact(voucher.account_id, voucher.partner_snapshot_id)
        raw, mime, digest = validate_proof_image(data)
        proofs = self.env["matjari.voucher.proof"].sudo().with_context({})
        domain = [("voucher_id", "=", voucher.id)]
        if proofs.search_count(domain + [("sha256", "=", digest)]):
            raise ValidationError(_("This proof was already attached."))
        if proofs.search_count(domain) >= 3:
            raise ValidationError(_("A request supports at most three proof images."))
        proof = proofs.create({"voucher_id": voucher.id, "side": side, "actor_id": self.env.uid,
                               "revision": voucher.revision + 1, "mime": mime, "size": len(raw),
                               "sha256": digest, "data": base64.b64encode(raw)})
        voucher.write({"revision": voucher.revision + 1})
        voucher._event(self.env.uid, side, "attach_proof", str(proof.id))
        return {"voucher": voucher._summary(), "proof": proof._metadata()}

    @api.model
    def _proofs(self, voucher_id, company_id=None):
        _, voucher = self._get(voucher_id, company_id)
        proofs = self.env["matjari.voucher.proof"].sudo().with_context({}).search(
            [("voucher_id", "=", voucher.id)], order="id")
        return {"rows": [p._metadata() for p in proofs]}

    @api.model
    def _proof_content(self, voucher_id, proof_id, company_id=None):
        _, voucher = self._get(voucher_id, company_id)
        proof = self.env["matjari.voucher.proof"].sudo().with_context({}, bin_size=False).search(
            [("voucher_id", "=", voucher.id), ("id", "=", record_id(proof_id))], limit=1)
        if not proof:
            raise AccessError(_("Proof unavailable."))
        data = proof.data
        return dict(proof._metadata(), data=data.decode("ascii") if isinstance(data, bytes) else data)

    def _payment_partner_type(self):
        return "customer"

    def _matches_payment(self, payment):
        self.ensure_one()
        return self.account_id.partner_id == self.partner_snapshot_id and self._matches_native_payment(self, payment)

    @api.model
    def _matches_native_payment(self, voucher, payment):
        partner_type = voucher._payment_partner_type()
        if (not payment or not payment.move_id or payment.move_id.state != "posted"
                or payment.state not in ("paid", "reconciled")
                or payment.company_id != voucher.company_id
                or payment.move_id.company_id != voucher.company_id
                or payment.partner_id != voucher.partner_snapshot_id
                or payment.partner_type != partner_type
                or payment.payment_type != ("inbound" if voucher.kind == "receipt" else "outbound")
                or payment.currency_id != voucher.currency_id
                or payment.move_id.origin_payment_id != payment
                or payment.move_id.date != voucher.payment_date
                or (voucher.method == "bank" and (not voucher.reference or payment.payment_reference != voucher.reference))
                or payment.date != voucher.payment_date
                or voucher.currency_id.compare_amounts(payment.amount, voucher.amount) != 0
                or payment.journal_id.type != ({"cash": "cash", "bank": "bank"}.get(voucher.method, payment.journal_id.type))):
            return False
        account_type = "asset_receivable" if partner_type == "customer" else "liability_payable"
        receivables = payment.move_id.line_ids.filtered(lambda l: l.account_id.account_type == account_type)
        sign = -1 if voucher.kind == "receipt" else 1
        return bool(receivables and all(l.partner_id == voucher.partner_snapshot_id
                    and l.currency_id == voucher.currency_id for l in receivables)
                    and voucher.currency_id.compare_amounts(
                        sign * sum(receivables.mapped("amount_currency")), voucher.amount) == 0)

    @api.model
    def _record_existing_payment(self, voucher, payment_id):
        # Internal worker of the unified approval transaction, not an RPC action.
        self._require_finance()
        if voucher.state != "confirmed" or voucher.payment_id:
            raise ValidationError(_("An unrecorded confirmed request is required."))
        if voucher.cancellation_state in ("pending", "agreed", "resolved"):
            raise ValidationError(_("Resolve cancellation before linking a payment."))
        self._require_active(voucher.account_id)
        self._require_contact(voucher.account_id, voucher.partner_snapshot_id)
        payment = self._get_matching_native_payment(voucher, payment_id)
        voucher.write({"payment_id": payment.id, "state": "accepted", "revision": voucher.revision + 1})
        voucher._event(self.env.uid, "merchant", "link_payment")
        return voucher._summary()

    @api.model
    def _native_payment_claimed_ids(self, payment_ids):
        return set(self._records().search([("payment_id", "in", payment_ids)]).mapped("payment_id").ids)

    @api.model
    def _get_matching_native_payment(self, voucher, payment_id):
        # Read native payment under the real accountant, with only the authorized company.
        payment = self._native_env(voucher)["account.payment"].search([
            ("id", "=", record_id(payment_id)), ("company_id", "=", voucher.company_id.id)], limit=1)
        if not payment:
            raise AccessError(_("Payment unavailable."))
        self.env.cr.execute("SELECT id FROM account_payment WHERE id = %s FOR UPDATE", [payment.id])
        payment.invalidate_recordset()
        if payment.move_id:
            self.env.cr.execute("SELECT id FROM account_move WHERE id = %s FOR UPDATE", [payment.move_id.id])
            payment.move_id.invalidate_recordset()
        if (voucher.method == "bank" and (not voucher.reference or payment.payment_reference != voucher.reference)):
            raise ValidationError(_("Bank reference does not match the request."))
        if (not voucher._matches_payment(payment.sudo().with_context({}))
                or payment.move_id.reversal_move_ids.filtered(lambda m: m.state != "cancel")):
            raise ValidationError(_("Payment does not match the accepted request."))
        if payment.id in self._native_payment_claimed_ids([payment.id]):
            raise ValidationError(_("Payment already linked."))
        return payment


class VoucherEvent(models.Model):
    _name = "matjari.voucher.event"
    _description = "Voucher audit event"
    _order = "id desc"

    voucher_id = fields.Many2one("matjari.voucher.request", required=True, ondelete="restrict", index=True)
    actor_id = fields.Many2one("res.users", required=True, ondelete="restrict")
    actor_side = fields.Selection(SIDES, required=True)
    action = fields.Char(required=True)
    revision = fields.Integer(required=True)
    reason = fields.Text()
    snapshot = fields.Text(required=True)


class VoucherProof(models.Model):
    _name = "matjari.voucher.proof"
    _description = "Private voucher proof image"
    _order = "id"

    voucher_id = fields.Many2one("matjari.voucher.request", required=True, index=True, ondelete="restrict")
    side = fields.Selection(SIDES, required=True)
    actor_id = fields.Many2one("res.users", required=True, ondelete="restrict")
    revision = fields.Integer(required=True)
    mime = fields.Selection([("image/jpeg", "JPEG"), ("image/png", "PNG")], required=True)
    size = fields.Integer(required=True)
    sha256 = fields.Char(required=True)
    # No public ir.attachment URL or token. Access only through scoped service.
    data = fields.Binary(required=True, attachment=False)
    _unique_digest = models.Constraint("UNIQUE(voucher_id, sha256)", "Duplicate proof.")

    def _metadata(self):
        self.ensure_one()
        return {"id": self.id, "side": self.side, "revision": self.revision, "mime": self.mime,
                "size": self.size, "sha256": self.sha256, "date": fields.Datetime.to_string(self.create_date)}

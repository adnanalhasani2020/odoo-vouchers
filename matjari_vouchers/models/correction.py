import hashlib
import json
import re

from odoo import api, fields, models, _
from odoo.exceptions import ValidationError


class VoucherCorrection(models.Model):
    _inherit = "matjari.voucher.request"

    replaces_id = fields.Many2one("matjari.voucher.request", ondelete="restrict", copy=False, index=True)
    replacement_source_revision = fields.Integer(copy=False)
    replacement_ids = fields.One2many("matjari.voucher.request", "replaces_id")
    _unique_replacement = models.Constraint("UNIQUE(replaces_id)", "A replacement request already exists.")

    def _summary(self):
        data = super()._summary()
        data.update(replaces_id=self.replaces_id.id or None,
                    replacement_id=self.replacement_ids[:1].id or None)
        return data

    @api.model
    def _replace_cancelled(self, voucher_id, revision, request_key, currency_id,
                           amount, payment_date, method, reference="", note="", company_id=None):
        side, original = self._get(voucher_id, company_id, lock=True)
        if original.state != "cancelled" or original.cancellation_state != "resolved":
            raise ValidationError(_("Only a resolved cancellation can be replaced."))
        if original._payment_status() not in ("unlinked", "cancelled", "reversed"):
            raise ValidationError(_("Original accounting resolution needs review."))
        self._require_active(original.account_id)
        self._require_contact(original.account_id, original.partner_snapshot_id)
        if not isinstance(request_key, str) or not re.fullmatch(r"[A-Za-z0-9_-]{16,80}", request_key):
            raise ValidationError(_("Invalid retry key."))
        payload = self._values(original.kind, currency_id, amount, payment_date, method, reference, note)
        digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
        if original.replacement_ids:
            replacement = original.replacement_ids[:1]
            if (replacement.origin == side and replacement.request_key == request_key
                    and replacement.request_digest == digest
                    and type(revision) is int and revision == original.replacement_source_revision):
                return replacement._summary()
            raise ValidationError(_("A different replacement already exists."))
        original._check_revision(revision)
        # Never repurpose a request created by another API call.
        if self._records().search_count([
                ("account_id", "=", original.account_id.id), ("origin", "=", side),
                ("request_key", "=", request_key)]):
            raise ValidationError(_("Use a new replacement request key."))
        row = self._submit(original.account_id.id, request_key, original.kind, currency_id,
                           amount, payment_date, method, reference, note, company_id)
        replacement = self._records().browse(row["id"])
        replacement.write({"replaces_id": original.id, "revision": replacement.revision + 1})
        replacement._event(self.env.uid, side, "replace_cancelled", str(original.id))
        original.write({"revision": original.revision + 1, "replacement_source_revision": revision})
        original._event(self.env.uid, side, "replacement_created", str(replacement.id))
        return replacement._summary()

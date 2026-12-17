import base64

from odoo import api, fields, models, _
from odoo.exceptions import AccessError, ValidationError
from odoo.addons.matjari_merchant_accounts.models.merchant import record_id
from odoo.addons.matjari_vouchers.models.voucher import validate_proof_image


class BusinessProofService(models.Model):
    _inherit = "matjari.business.voucher"

    @api.model
    def _attach_proof(self, company_id, request_id, revision, data):
        company, row = self._get(company_id, request_id, lock=True)
        row._check_revision(revision)
        if row.state != "pending" or row._proposer() != company:
            raise AccessError(_("Only the current proposing company may attach proof before recording."))
        other = row.payee_id if company == row.payer_id else row.payer_id
        self._allowed_pair(company, other)
        self._lock_pair(company, other)
        self._allowed_pair(company, other)
        raw, mime, digest = validate_proof_image(data)
        proofs = self.env["matjari.business.voucher.proof"].sudo().with_context({})
        domain = [("request_id", "=", row.id)]
        if proofs.search_count(domain + [("sha256", "=", digest)]):
            raise ValidationError(_("Proof already attached."))
        if proofs.search_count(domain) >= 3:
            raise ValidationError(_("At most three proof images per request."))
        proof = proofs.create({"request_id": row.id, "company_id": company.id,
            "actor_id": self.env.uid, "revision": row.revision + 1, "mime": mime,
            "size": len(raw), "sha256": digest, "data": base64.b64encode(raw)})
        row.write({"revision": row.revision + 1})
        row._event(company, self.env.uid, "attach_proof")
        return {"voucher": row._summary(company), "proof": proof._metadata()}

    @api.model
    def _proofs(self, company_id, request_id):
        _, row = self._get(company_id, request_id)
        proofs = self.env["matjari.business.voucher.proof"].sudo().with_context({}).search(
            [("request_id", "=", row.id)], order="id")
        return {"rows": [p._metadata() for p in proofs]}

    @api.model
    def _proof_content(self, company_id, request_id, proof_id):
        _, row = self._get(company_id, request_id)
        proof = self.env["matjari.business.voucher.proof"].sudo().with_context({}, bin_size=False).search(
            [("request_id", "=", row.id), ("id", "=", record_id(proof_id))], limit=1)
        if not proof:
            raise AccessError(_("Proof unavailable."))
        data = proof.data
        return dict(proof._metadata(), data=data.decode("ascii") if isinstance(data, bytes) else data)


class BusinessProof(models.Model):
    _name = "matjari.business.voucher.proof"
    _description = "Private business voucher proof"
    _order = "id"

    request_id = fields.Many2one("matjari.business.voucher", required=True, ondelete="restrict", index=True)
    company_id = fields.Many2one("res.company", required=True, ondelete="restrict")
    actor_id = fields.Many2one("res.users", required=True, ondelete="restrict")
    revision = fields.Integer(required=True)
    mime = fields.Selection([("image/jpeg", "JPEG"), ("image/png", "PNG")], required=True)
    size = fields.Integer(required=True)
    sha256 = fields.Char(required=True)
    data = fields.Binary(required=True, attachment=False)
    _unique_digest = models.Constraint("UNIQUE(request_id, sha256)", "Duplicate proof.")

    def _metadata(self):
        self.ensure_one()
        return {"id": self.id, "company_id": self.company_id.id, "revision": self.revision,
                "mime": self.mime, "size": self.size, "sha256": self.sha256,
                "date": fields.Datetime.to_string(self.create_date)}

from odoo import api, fields, models, _
from odoo.exceptions import AccessError


class AccountPayment(models.Model):
    _inherit = "account.payment"

    matjari_has_voucher_request = fields.Boolean(
        compute="_compute_matjari_has_voucher_request", compute_sudo=False,
        groups="account.group_account_manager")

    def _matjari_voucher(self):
        self.ensure_one()
        self.check_access("read")
        service = self.env["matjari.voucher.request"].with_context({})
        service._party_domain(self.company_id.id)
        service._require_finance()
        return service._records().search([
            ("payment_id", "=", self.id), ("company_id", "=", self.company_id.id),
            ("customer_id", "!=", self.env.uid)], limit=1)

    @api.depends("company_id")
    @api.depends_context("uid", "company")
    def _compute_matjari_has_voucher_request(self):
        for payment in self:
            try:
                payment.matjari_has_voucher_request = bool(payment.id and payment._matjari_voucher())
            except AccessError:
                payment.matjari_has_voucher_request = False

    def action_open_matjari_voucher(self):
        self.ensure_one()
        voucher = self._matjari_voucher()
        if not voucher:
            raise AccessError(_("No authorized voucher request linked to this payment."))
        return {"type": "ir.actions.act_url", "target": "self",
                "url": "/vouchers/view/%s?company_id=%s" % (voucher.id, self.company_id.id)}

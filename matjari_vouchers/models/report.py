from odoo import api, models, _
from odoo.exceptions import AccessError


class VoucherReport(models.AbstractModel):
    _name = "report.matjari_vouchers.voucher_document"
    _description = "Authorized voucher request document"

    @api.model
    def _get_report_values(self, docids, data=None):
        # The generic Odoo report URL also reaches this method. Never trust
        # caller-supplied summary, company context, or arbitrary record IDs.
        if not isinstance(docids, (list, tuple)) or len(docids) != 1:
            raise AccessError(_("Select one authorized voucher."))
        company_id = (data or {}).get("company_id")
        service = self.env["matjari.voucher.request"].with_context({})
        _, voucher = service._get(docids[0], company_id)
        return {"doc_ids": [voucher.id], "doc_model": service._name,
                "row": voucher._summary()}

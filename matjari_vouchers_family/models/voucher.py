from odoo import api, models, _
from odoo.exceptions import AccessError
from odoo.addons.matjari_merchant_accounts.models.merchant import record_id


class VoucherFamily(models.Model):
    _inherit = "matjari.voucher.request"

    def _family_invoice_attribution(self, voucher, invoice):
        """Only classify a posted invoice fully attributable to one family.
        Mixed personal/delegated invoices must never imply a family-only amount.
        No authorization is granted by this helper.
        """
        if (not invoice or invoice.state != "posted" or invoice.move_type != "out_invoice"
                or invoice.company_id != voucher.company_id
                or invoice.partner_id != voucher.partner_snapshot_id
                or invoice.currency_id != voucher.currency_id):
            return None
        lines = invoice.invoice_line_ids.filtered(lambda l: l.display_type == "product")
        if not lines or any(not l.sale_line_ids for l in lines):
            return None
        orders = lines.sale_line_ids.order_id
        if not orders or any(not o.family_grant_id or not o.family_buyer_id
                or o.state != "sale" or o.company_id != voucher.company_id
                or o.partner_id != voucher.partner_snapshot_id
                or o.currency_id != invoice.currency_id for o in orders):
            return None
        grants = orders.family_grant_id
        families = grants.member_id.family_id
        if (len(families) != 1 or families.owner_id != voucher.customer_id
                or families.owner_id.partner_id != voucher.partner_snapshot_id
                or any(o.family_buyer_id != o.family_grant_id.member_id.user_id
                       or o.family_grant_id.company_id != voucher.company_id
                       or o.family_grant_id.scope_id.sponsor_id != voucher.customer_id for o in orders)):
            return None
        return {"family_id": families.id, "source": "sale",
                "orders": [{"id": o.id, "reference": o.name} for o in orders.sorted("id")]}

    @api.model
    def _family_allocations(self, voucher_id, family_id):
        # Owner only; no access on the basis of membership or spending grant.
        family = self.env["matjari.family"].with_context({})._owned(record_id(family_id))
        side, voucher = self._get(voucher_id)
        if side != "customer" or voucher.customer_id.id != family.owner_id.id:
            raise AccessError(_("Family owner required."))
        native = self._settlement_history(voucher.id)
        rows = []
        for item in native["rows"]:
            invoice = self.env["account.move"].sudo().with_context({}).browse(item["invoice_id"]).exists()
            attribution = self._family_invoice_attribution(voucher, invoice)
            if attribution and attribution["family_id"] == family.id:
                rows.append(dict(item, orders=attribution["orders"], source=attribution.get("source", "sale")))
        return {"family_id": family.id, "voucher_id": voucher.id,
                "currency_id": voucher.currency_id.id, "status": native["status"],
                "rows": rows, "basis": "current_native_invoice_allocations",
                "other_allocations_excluded": len(rows) != len(native["rows"]) or native.get("other_matches_hidden", False)}

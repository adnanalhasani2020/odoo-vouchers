from odoo import http
from odoo.http import request


class FamilyVoucherAPI(http.Controller):
    @http.route("/vouchers/v1/family/allocations", type="jsonrpc", auth="user", methods=["POST"])
    def allocations(self, voucher_id, family_id):
        return request.env["matjari.voucher.request"].with_context({})._family_allocations(voucher_id, family_id)

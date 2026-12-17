from odoo import http
from odoo.http import request


class VoucherPOSAPI(http.Controller):
    @http.route("/vouchers/v1/pos/allocations", type="jsonrpc", auth="user", methods=["POST"])
    def allocations(self, voucher_id, company_id=None):
        return request.env["matjari.voucher.request"].with_context({})._pos_allocations(voucher_id, company_id)

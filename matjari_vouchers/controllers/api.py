from odoo import http
from odoo.http import request


class VoucherRequests(http.Controller):
    def _service(self):
        return request.env["matjari.voucher.request"].with_context({})

    @http.route("/vouchers/v1/submit", type="jsonrpc", auth="user", methods=["POST"])
    def submit(self, account_id, request_key, kind, currency_id, amount, payment_date,
               method, reference="", note="", company_id=None):
        return self._service()._submit(account_id, request_key, kind, currency_id, amount,
                                       payment_date, method, reference, note, company_id)

    @http.route("/vouchers/v1/list", type="jsonrpc", auth="user", methods=["POST"])
    def list_requests(self, company_id=None, account_id=None, state=None, before_id=None):
        return self._service()._list_requests(company_id, account_id, state, before_id)

    @http.route("/vouchers/v1/detail", type="jsonrpc", auth="user", methods=["POST"])
    def detail(self, voucher_id, company_id=None):
        return self._service()._detail(voucher_id, company_id)

    @http.route("/vouchers/v1/history", type="jsonrpc", auth="user", methods=["POST"])
    def history(self, voucher_id, company_id=None, before_id=None):
        return self._service()._history(voucher_id, company_id, before_id)

    @http.route("/vouchers/v1/decide", type="jsonrpc", auth="user", methods=["POST"])
    def decide(self, voucher_id, revision, action, company_id=None, reason="", proposal=None):
        return self._service()._decide(voucher_id, revision, action, company_id, reason, proposal)

    @http.route("/vouchers/v1/link_payment", type="jsonrpc", auth="user", methods=["POST"])
    def link_payment(self, voucher_id, revision, payment_id, company_id):
        return self._service()._link_payment(voucher_id, revision, payment_id, company_id)

    @http.route("/vouchers/v1/currencies", type="jsonrpc", auth="user", methods=["POST"])
    def currencies(self, account_id, company_id=None):
        return self._service()._currencies(account_id, company_id)

    @http.route("/vouchers/v1/proof/add", type="jsonrpc", auth="user", methods=["POST"])
    def proof_add(self, voucher_id, revision, data, company_id=None):
        return self._service()._attach_proof(voucher_id, revision, data, company_id)

    @http.route("/vouchers/v1/proof/list", type="jsonrpc", auth="user", methods=["POST"])
    def proof_list(self, voucher_id, company_id=None):
        return self._service()._proofs(voucher_id, company_id)

    @http.route("/vouchers/v1/proof/content", type="jsonrpc", auth="user", methods=["POST"])
    def proof_content(self, voucher_id, proof_id, company_id=None):
        return self._service()._proof_content(voucher_id, proof_id, company_id)

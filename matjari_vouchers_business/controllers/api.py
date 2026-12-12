from odoo import http
from odoo.http import request


class BusinessVoucherAPI(http.Controller):
    def _service(self):
        return request.env["matjari.business.voucher"].with_context({})

    @http.route("/vouchers/v1/business/counterparties", type="jsonrpc", auth="user", methods=["POST"])
    def counterparties(self, company_id):
        return self._service()._counterparties(company_id)

    @http.route("/vouchers/v1/business/submit", type="jsonrpc", auth="user", methods=["POST"])
    def submit(self, company_id, counterparty_id, direction, request_key, currency_id,
               amount, payment_date, method, reference="", note=""):
        return self._service()._submit(company_id, counterparty_id, direction, request_key,
                                      currency_id, amount, payment_date, method, reference, note)

    @http.route("/vouchers/v1/business/list", type="jsonrpc", auth="user", methods=["POST"])
    def list_requests(self, company_id, before_id=None, state=None):
        return self._service()._list(company_id, before_id, state)

    @http.route("/vouchers/v1/business/detail", type="jsonrpc", auth="user", methods=["POST"])
    def detail(self, company_id, request_id):
        return self._service()._detail(company_id, request_id)

    @http.route("/vouchers/v1/business/history", type="jsonrpc", auth="user", methods=["POST"])
    def history(self, company_id, request_id, before_id=None):
        return self._service()._history(company_id, request_id, before_id)

    @http.route("/vouchers/v1/business/decide", type="jsonrpc", auth="user", methods=["POST"])
    def decide(self, company_id, request_id, revision, action, reason=""):
        return self._service()._decide_without_payment(company_id, request_id, revision, action, reason)

    @http.route("/vouchers/v1/business/approval/options", type="jsonrpc", auth="user", methods=["POST"])
    def options(self, company_id, request_id):
        return self._service()._options(company_id, request_id)

    @http.route("/vouchers/v1/business/approval/confirm", type="jsonrpc", auth="user", methods=["POST"])
    def approve(self, company_id, request_id, revision, confirmed, method_line_id=None, payment_id=None):
        return self._service()._approve_and_record(company_id, request_id, revision, confirmed,
                                                  method_line_id, payment_id)

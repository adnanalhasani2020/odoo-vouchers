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

    @http.route("/vouchers/v1/business/counter", type="jsonrpc", auth="user", methods=["POST"])
    def counter(self, company_id, request_id, revision, amount, payment_date, method,
                reference="", note="", reason=""):
        return self._service()._counter(company_id, request_id, revision, amount, payment_date,
                                         method, reference, note, reason)

    @http.route("/vouchers/v1/business/cancel/request", type="jsonrpc", auth="user", methods=["POST"])
    def cancel_request(self, company_id, request_id, revision, reason):
        return self._service()._cancel_request(company_id, request_id, revision, reason)

    @http.route("/vouchers/v1/business/cancel/decide", type="jsonrpc", auth="user", methods=["POST"])
    def cancel_decide(self, company_id, request_id, revision, accept, reason=""):
        return self._service()._cancel_decide(company_id, request_id, revision, accept, reason)

    @http.route("/vouchers/v1/business/cancel/withdraw", type="jsonrpc", auth="user", methods=["POST"])
    def cancel_withdraw(self, company_id, request_id, revision):
        return self._service()._cancel_withdraw(company_id, request_id, revision)

    @http.route("/vouchers/v1/business/cancel/resolve", type="jsonrpc", auth="user", methods=["POST"])
    def cancel_resolve(self, company_id, request_id, revision, reason, reversal_id=None):
        return self._service()._cancel_resolve(company_id, request_id, revision, reason, reversal_id)

    @http.route("/vouchers/v1/business/settlement/options", type="jsonrpc", auth="user", methods=["POST"])
    def settlement_options(self, company_id, request_id, before_id=None):
        return self._service()._settlement_options(company_id, request_id, before_id)

    @http.route("/vouchers/v1/business/settlement/confirm", type="jsonrpc", auth="user", methods=["POST"])
    def settlement_confirm(self, company_id, request_id, revision, invoice_id, confirmed, expected_amount):
        return self._service()._settle_invoice(company_id, request_id, revision, invoice_id, confirmed, expected_amount)

    @http.route("/vouchers/v1/business/settlement/history", type="jsonrpc", auth="user", methods=["POST"])
    def settlement_history(self, company_id, request_id):
        return self._service()._settlement_history(company_id, request_id)

    @http.route("/vouchers/v1/business/proof/add", type="jsonrpc", auth="user", methods=["POST"])
    def proof_add(self, company_id, request_id, revision, data):
        return self._service()._attach_proof(company_id, request_id, revision, data)

    @http.route("/vouchers/v1/business/proof/list", type="jsonrpc", auth="user", methods=["POST"])
    def proof_list(self, company_id, request_id):
        return self._service()._proofs(company_id, request_id)

    @http.route("/vouchers/v1/business/proof/content", type="jsonrpc", auth="user", methods=["POST"])
    def proof_content(self, company_id, request_id, proof_id):
        return self._service()._proof_content(company_id, request_id, proof_id)

    @http.route("/vouchers/v1/business/report", type="jsonrpc", auth="user", methods=["POST"])
    def report(self, company_id, start_date, end_date, counterparty_id=None):
        return self._service()._activity_report(company_id, start_date, end_date, counterparty_id)

    @http.route("/vouchers/v1/business/settlement/batch/preview", type="jsonrpc", auth="user", methods=["POST"])
    def batch_preview(self, company_id, request_id, invoice_ids):
        return self._service()._settlement_batch_preview(company_id, request_id, invoice_ids)

    @http.route("/vouchers/v1/business/settlement/batch/confirm", type="jsonrpc", auth="user", methods=["POST"])
    def batch_confirm(self, company_id, request_id, revision, allocations, confirmed):
        return self._service()._settlement_batch_confirm(company_id, request_id, revision, allocations, confirmed)

    @http.route("/vouchers/v1/business/settlement/cross/options", type="jsonrpc", auth="user", methods=["POST"])
    def cross_options(self, company_id, request_id, before_id=None):
        return self._service()._cross_options(company_id, request_id, before_id)

    @http.route("/vouchers/v1/business/settlement/cross/confirm", type="jsonrpc", auth="user", methods=["POST"])
    def cross_confirm(self, company_id, request_id, revision, invoice_id, token, confirmed):
        return self._service()._cross_confirm(company_id, request_id, revision, invoice_id, token, confirmed)

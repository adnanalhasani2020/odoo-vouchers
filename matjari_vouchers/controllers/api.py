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

    @http.route("/vouchers/v1/submission/status", type="jsonrpc", auth="user", methods=["POST"])
    def submission_status(self, account_id, request_key, company_id=None, original_id=None):
        return self._service()._submission_status(account_id, request_key, company_id, original_id)

    @http.route("/vouchers/v1/list", type="jsonrpc", auth="user", methods=["POST"])
    def list_requests(self, company_id=None, account_id=None, state=None, before_id=None,
                      kind=None, direction=None, cancellation_state=None, query=""):
        return self._service()._list_requests(company_id, account_id, state, before_id,
                                              kind, direction, cancellation_state, query)

    @http.route("/vouchers/v1/detail", type="jsonrpc", auth="user", methods=["POST"])
    def detail(self, voucher_id, company_id=None):
        return self._service()._detail(voucher_id, company_id)

    @http.route("/vouchers/v1/history", type="jsonrpc", auth="user", methods=["POST"])
    def history(self, voucher_id, company_id=None, before_id=None):
        return self._service()._history(voucher_id, company_id, before_id)

    @http.route("/vouchers/v1/decide", type="jsonrpc", auth="user", methods=["POST"])
    def decide(self, voucher_id, revision, action, company_id=None, reason="", proposal=None):
        return self._service()._decide(voucher_id, revision, action, company_id, reason, proposal)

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

    @http.route("/vouchers/v1/cancel/request", type="jsonrpc", auth="user", methods=["POST"])
    def cancel_request(self, voucher_id, revision, reason, company_id=None):
        return self._service()._cancel_request(voucher_id, revision, reason, company_id)

    @http.route("/vouchers/v1/cancel/decide", type="jsonrpc", auth="user", methods=["POST"])
    def cancel_decide(self, voucher_id, revision, accept, reason="", company_id=None):
        return self._service()._cancel_decide(voucher_id, revision, accept, reason, company_id)

    @http.route("/vouchers/v1/cancel/resolve", type="jsonrpc", auth="user", methods=["POST"])
    def cancel_resolve(self, voucher_id, revision, company_id, reason):
        return self._service()._cancel_resolve(voucher_id, revision, company_id, reason)

    @http.route("/vouchers/v1/counts", type="jsonrpc", auth="user", methods=["POST"])
    def counts(self, company_id=None, account_id=None):
        return self._service()._counts(company_id, account_id)

    @http.route("/vouchers/v1/cancel/withdraw", type="jsonrpc", auth="user", methods=["POST"])
    def cancel_withdraw(self, voucher_id, revision, company_id=None):
        return self._service()._cancel_withdraw(voucher_id, revision, company_id)

    @http.route("/vouchers/v1/reversal/link", type="jsonrpc", auth="user", methods=["POST"])
    def reversal_link(self, voucher_id, revision, company_id, reversal_id, reason):
        return self._service()._link_reversal(voucher_id, revision, company_id, reversal_id, reason)

    @http.route("/vouchers/v1/reversal/create", type="jsonrpc", auth="user", methods=["POST"])
    def reversal_create(self, voucher_id, revision, company_id, confirmed, reason):
        return self._service()._create_reversal(voucher_id, revision, company_id, confirmed, reason)

    @http.route("/vouchers/v1/replace", type="jsonrpc", auth="user", methods=["POST"])
    def replace_cancelled(self, voucher_id, revision, request_key, currency_id, amount,
                          payment_date, method, reference="", note="", company_id=None):
        return self._service()._replace_cancelled(voucher_id, revision, request_key, currency_id,
                                                  amount, payment_date, method, reference, note, company_id)

    @http.route("/vouchers/v1/settlement/options", type="jsonrpc", auth="user", methods=["POST"])
    def settlement_options(self, voucher_id, company_id, before_id=None):
        return self._service()._settlement_options(voucher_id, company_id, before_id)

    @http.route("/vouchers/v1/settlement/confirm", type="jsonrpc", auth="user", methods=["POST"])
    def settlement_confirm(self, voucher_id, revision, company_id, invoice_id, confirmed, expected_amount):
        return self._service()._settle_invoice(voucher_id, revision, company_id, invoice_id, confirmed, expected_amount)

    @http.route("/vouchers/v1/settlement/history", type="jsonrpc", auth="user", methods=["POST"])
    def settlement_history(self, voucher_id, company_id=None):
        return self._service()._settlement_history(voucher_id, company_id)

    @http.route("/vouchers/v1/report", type="jsonrpc", auth="user", methods=["POST"])
    def report(self, start_date, end_date, company_id=None, account_id=None):
        return self._service()._activity_report(start_date, end_date, company_id, account_id)

    @http.route("/vouchers/v1/approval/options", type="jsonrpc", auth="user", methods=["POST"])
    def approval_options(self, voucher_id, company_id):
        return self._service()._approval_options(voucher_id, company_id)

    @http.route("/vouchers/v1/approval/confirm", type="jsonrpc", auth="user", methods=["POST"])
    def approval_confirm(self, voucher_id, revision, company_id, confirmed,
                         method_line_id=None, payment_id=None):
        return self._service()._approve_and_record(voucher_id, revision, company_id, confirmed,
                                                    method_line_id, payment_id)

    @http.route("/vouchers/v1/settlement/batch/preview", type="jsonrpc", auth="user", methods=["POST"])
    def batch_preview(self, voucher_id, company_id, invoice_ids):
        return self._service()._settlement_batch_preview(voucher_id, company_id, invoice_ids)

    @http.route("/vouchers/v1/settlement/batch/confirm", type="jsonrpc", auth="user", methods=["POST"])
    def batch_confirm(self, voucher_id, revision, company_id, allocations, confirmed):
        return self._service()._settlement_batch_confirm(voucher_id, revision, company_id, allocations, confirmed)

    @http.route("/vouchers/v1/settlement/cross/options", type="jsonrpc", auth="user", methods=["POST"])
    def cross_options(self, voucher_id, company_id, before_id=None):
        return self._service()._cross_options(voucher_id, company_id, before_id)

    @http.route("/vouchers/v1/settlement/cross/confirm", type="jsonrpc", auth="user", methods=["POST"])
    def cross_confirm(self, voucher_id, revision, company_id, invoice_id, token, confirmed):
        return self._service()._cross_confirm(voucher_id, revision, company_id, invoice_id, token, confirmed)

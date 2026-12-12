from odoo import http
from odoo.exceptions import AccessError, ValidationError
from odoo.http import request

from odoo.addons.matjari_merchant_accounts.models.merchant import record_id


def optional_id(value):
    if value in (None, ""):
        return None
    if not isinstance(value, str) or not value.isascii() or not value.isdecimal() or len(value) > 10:
        raise ValidationError("Invalid identifier.")
    return record_id(int(value))


class VoucherPages(http.Controller):
    def _service(self):
        return request.env["matjari.voucher.request"].with_context({})

    def _page(self, template, values):
        response = request.render("matjari_vouchers." + template, values)
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    @http.route("/vouchers", type="http", auth="user", methods=["GET"])
    def home(self, **kwargs):
        user = request.env.user
        account_service = request.env["matjari.merchant.account"].with_context({})
        companies = []
        if user._is_internal() and user.has_group("account.group_account_manager"):
            for company in user.company_ids:
                try:
                    account_service._manager(company.id)
                except AccessError:
                    continue
                companies.append({"id": company.id, "name": company.name})
        try:
            account_service._customer()
            customer = True
        except AccessError:
            customer = False
        return self._page("voucher_home", {"companies": companies, "customer": customer})

    @http.route("/vouchers/inbox", type="http", auth="user", methods=["GET"])
    def inbox(self, company_id=None, state=None, kind=None, direction=None, before_id=None, query="", **kwargs):
        cid = optional_id(company_id)
        service = self._service()
        rows = service._list_requests(cid, state=state or None, kind=kind or None,
                                      direction=direction or None, before_id=optional_id(before_id), query=query)
        return self._page("voucher_inbox", {"rows": rows["rows"], "counts": service._counts(cid),
                          "cursor": rows["next_before_id"], "cid": cid or "",
                          "state": state or "", "kind": kind or "", "direction": direction or "", "query": query})

    @http.route("/vouchers/view/<int:voucher_id>", type="http", auth="user", methods=["GET"])
    def detail(self, voucher_id, company_id=None, **kwargs):
        cid = optional_id(company_id)
        service = self._service()
        side, voucher = service._get(voucher_id, cid)
        return self._page("voucher_detail", {"row": voucher._summary(), "side": side, "cid": cid or "",
                          "history": service._history(voucher_id, cid)["rows"],
                          "proofs": service._proofs(voucher_id, cid)["rows"]})

    @http.route("/vouchers/view/<int:voucher_id>/decision", type="http", auth="user", methods=["POST"], csrf=True)
    def decision(self, voucher_id, revision, operation, company_id=None, reason="", **kwargs):
        cid = optional_id(company_id)
        rev = optional_id(revision)
        service = self._service()
        if operation in ("accept", "reject", "withdraw"):
            service._decide(voucher_id, rev, operation, cid, reason)
        elif operation == "cancel_request":
            service._cancel_request(voucher_id, rev, reason, cid)
        elif operation in ("cancel_accept", "cancel_reject"):
            service._cancel_decide(voucher_id, rev, operation == "cancel_accept", reason, cid)
        elif operation == "cancel_withdraw":
            service._cancel_withdraw(voucher_id, rev, cid)
        else:
            raise ValidationError("Unsupported action.")
        return request.redirect("/vouchers/view/%s?company_id=%s" % (voucher_id, cid or ""), code=303)

    @http.route("/vouchers/view/<int:voucher_id>/pdf", type="http", auth="user", methods=["GET"])
    def pdf(self, voucher_id, company_id=None, **kwargs):
        cid = optional_id(company_id)
        self._service()._get(voucher_id, cid)
        pdf, kind = request.env["ir.actions.report"].with_context({})._render_qweb_pdf(
            "matjari_vouchers.action_voucher_document", [voucher_id], data={"company_id": cid})
        if kind != "pdf" or not pdf.startswith(b"%PDF"):
            raise ValidationError("PDF renderer unavailable.")
        return request.make_response(pdf, headers=[
            ("Content-Type", "application/pdf"),
            ("Content-Disposition", 'attachment; filename="voucher-%s.pdf"' % voucher_id),
            ("Cache-Control", "private, no-store"), ("X-Content-Type-Options", "nosniff"),
        ])

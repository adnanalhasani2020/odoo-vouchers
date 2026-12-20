import base64
import csv
import io
from uuid import uuid4

from odoo import fields, http
from odoo.exceptions import AccessError, ValidationError
from odoo.http import request
from odoo.addons.matjari_vouchers.controllers.pages import optional_id, batch_form_ids, batch_form_allocations, voucher_label


class BusinessVoucherPages(http.Controller):
    def _service(self):
        return request.env["matjari.business.voucher"].with_context({})

    def _page(self, name, values):
        values = dict(values, voucher_label=voucher_label)
        response = request.render("matjari_vouchers_business." + name, values)
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    def _back(self, cid, rid):
        return request.redirect("/vouchers/business/view/%s?company_id=%s" % (rid, cid), code=303)

    @http.route("/vouchers/business", type="http", auth="user", methods=["GET"])
    def inbox(self, company_id=None, before_id=None, state=None, **kwargs):
        service = self._service()
        cid = optional_id(company_id)
        if cid is None:
            companies = []
            for company in request.env.user.company_ids:
                try:
                    service._actor_company(company.id)
                except AccessError:
                    continue
                companies.append({"id": company.id, "name": company.name})
            return self._page("business_home", {"companies": companies})
        company = service._actor_company(cid)
        rows = service._list(cid, optional_id(before_id), state or None)
        return self._page("business_inbox", {"cid": cid, "company": company.name,
            "rows": rows["rows"], "cursor": rows["next_before_id"], "state": state or ""})

    @http.route("/vouchers/business/new", type="http", auth="user", methods=["GET"])
    def new(self, company_id, **kwargs):
        cid = optional_id(company_id)
        company = self._service()._actor_company(cid)
        currencies = company.currency_id
        if company.matjari_voucher_foreign_currency_enabled:
            currencies = company.env["res.currency"].search([("active", "=", True)], order="name")
        return self._page("business_new", {"cid": cid, "company": company.name,
            "currency": company.currency_id.name, "currency_id": company.currency_id.id,
            "currencies": [{"id": curr.id, "name": curr.name} for curr in currencies],
            "counterparties": self._service()._counterparties(cid),
            "key": uuid4().hex, "today": fields.Date.to_string(fields.Date.today())})

    @http.route("/vouchers/business/new", type="http", auth="user", methods=["POST"], csrf=True)
    def create(self, company_id, counterparty_id, direction, request_key, amount, payment_date,
               method, reference="", note="", currency_id=None, **kwargs):
        cid = optional_id(company_id)
        service = self._service()
        company = service._actor_company(cid)
        row = service._submit(cid, optional_id(counterparty_id), direction, request_key,
            optional_id(currency_id) if currency_id else company.currency_id.id, amount, payment_date, method, reference, note)
        return self._back(cid, row["id"])

    @http.route("/vouchers/business/view/<int:rid>", type="http", auth="user", methods=["GET"])
    def detail(self, rid, company_id, before_id=None, **kwargs):
        cid = optional_id(company_id)
        service = self._service()
        company, voucher = service._get(cid, rid)
        row = voucher._summary(company)
        approval, settlement = None, None
        try:
            approval = service._options(cid, rid)
        except (AccessError, ValidationError):
            pass
        try:
            settlement = service._settlement_options(cid, rid, optional_id(before_id))
        except (AccessError, ValidationError):
            pass
        cross = None
        if settlement is not None and company.matjari_voucher_foreign_currency_enabled:
            try:
                cross = service._cross_options(cid, rid, optional_id(kwargs.get("cross_before_id")))
            except (AccessError, ValidationError):
                pass
        return self._page("business_detail", {"cid": cid, "row": row, "approval": approval, "cross": cross,
            "settlement": settlement, "allocations": service._settlement_history(cid, rid),
            "history": service._history(cid, rid)["rows"], "proofs": service._proofs(cid, rid)["rows"],
            "amount_text": format(row["amount"], ".6f").rstrip("0").rstrip("."),
            "today": fields.Date.to_string(fields.Date.today())})

    @http.route("/vouchers/business/view/<int:rid>/action", type="http", auth="user", methods=["POST"], csrf=True)
    def action(self, rid, company_id, revision, operation, reason="", amount=None, payment_date=None,
               method=None, reference="", note="", confirmed=None, method_line_id=None, payment_id=None,
               invoice_id=None, expected_amount=None, reversal_id=None, **kwargs):
        cid, rev = optional_id(company_id), optional_id(revision)
        service = self._service()
        if operation in ("reject", "withdraw"):
            service._decide_without_payment(cid, rid, rev, operation, reason)
        elif operation == "counter":
            service._counter(cid, rid, rev, amount, payment_date, method, reference, note, reason)
        elif operation == "approve":
            service._approve_and_record(cid, rid, rev, confirmed == "yes",
                                        optional_id(method_line_id), optional_id(payment_id))
        elif operation == "cancel_request":
            service._cancel_request(cid, rid, rev, reason)
        elif operation in ("cancel_accept", "cancel_reject"):
            service._cancel_decide(cid, rid, rev, operation == "cancel_accept", reason)
        elif operation == "cancel_withdraw":
            service._cancel_withdraw(cid, rid, rev)
        elif operation == "cancel_resolve":
            service._cancel_resolve(cid, rid, rev, reason, optional_id(reversal_id))
        elif operation == "settle":
            service._settle_invoice(cid, rid, rev, optional_id(invoice_id),
                                    confirmed == "yes", expected_amount)
        else:
            raise ValidationError("Unsupported operation.")
        return self._back(cid, rid)

    @http.route("/vouchers/business/view/<int:rid>/proof", type="http", auth="user", methods=["POST"], csrf=True)
    def upload(self, rid, company_id, revision, **kwargs):
        cid = optional_id(company_id)
        service = self._service()
        service._get(cid, rid)
        upload = request.httprequest.files.get("proof")
        if not upload:
            raise ValidationError("Choose a proof image.")
        raw = upload.stream.read(2 * 1024 * 1024 + 1)
        if len(raw) > 2 * 1024 * 1024:
            raise ValidationError("Image proof must be at most 2 MiB.")
        service._attach_proof(cid, rid, optional_id(revision), base64.b64encode(raw).decode("ascii"))
        return self._back(cid, rid)

    @http.route("/vouchers/business/view/<int:rid>/proof/<int:pid>", type="http", auth="user", methods=["GET"])
    def proof(self, rid, pid, company_id, **kwargs):
        item = self._service()._proof_content(optional_id(company_id), rid, pid)
        ext = "jpg" if item["mime"] == "image/jpeg" else "png"
        return request.make_response(base64.b64decode(item["data"], validate=True), headers=[
            ("Content-Type", item["mime"]),
            ("Content-Disposition", 'attachment; filename="proof-%s.%s"' % (pid, ext)),
            ("Cache-Control", "private, no-store"), ("X-Content-Type-Options", "nosniff"),
        ])

    @http.route("/vouchers/business/view/<int:rid>/receipt", type="http", auth="user", methods=["GET"])
    def native_receipt(self, rid, company_id, **kwargs):
        company, row = self._service()._get(optional_id(company_id), rid)
        own = row._side(company)
        if own._payment_status() != "linked":
            raise ValidationError("A valid native payment is required.")
        env = request.env["matjari.voucher.request"].with_context({})._native_env(own)
        payment = env["account.payment"].search([("id", "=", own.payment_id.id),
                                                ("company_id", "=", company.id)], limit=1)
        if not payment:
            raise AccessError("Native payment unavailable.")
        pdf, kind = payment.env["ir.actions.report"]._render_qweb_pdf(
            "account.action_report_payment_receipt", [payment.id])
        if kind != "pdf" or not pdf.startswith(b"%PDF"):
            raise ValidationError("Native PDF renderer unavailable.")
        return request.make_response(pdf, headers=[
            ("Content-Type", "application/pdf"),
            ("Content-Disposition", 'attachment; filename="odoo-payment-%s.pdf"' % payment.id),
            ("Cache-Control", "private, no-store"), ("X-Content-Type-Options", "nosniff"),
        ])

    @http.route("/vouchers/business/report", type="http", auth="user", methods=["GET"])
    def activity_report(self, company_id, start_date=None, end_date=None, counterparty_id=None, **kwargs):
        cid = optional_id(company_id)
        service = self._service()
        today = fields.Date.today()
        start_date = start_date or today.replace(day=1).isoformat()
        end_date = end_date or today.isoformat()
        report = service._activity_report(cid, start_date, end_date, optional_id(counterparty_id))
        return self._page("business_report", {"cid": cid, "report": report,
                                              "counterparty_id": optional_id(counterparty_id) or ""})

    @http.route("/vouchers/business/report/csv", type="http", auth="user", methods=["GET"])
    def activity_csv(self, company_id, start_date, end_date, counterparty_id=None, **kwargs):
        report = self._service()._activity_report(optional_id(company_id), start_date,
                                                  end_date, optional_id(counterparty_id))
        output = io.StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow(["basis", "start_date", "end_date", "counterparty", "direction",
                         "currency", "state", "count", "requested_amount"])
        def safe(value):
            return "'" + value if value.lstrip().startswith(("=", "+", "-", "@")) or value.startswith(("\t", "\r", "\n")) else value
        for row in report["rows"]:
            writer.writerow([report["basis"], start_date, end_date, safe(row["counterparty"]),
                row["direction"], safe(row["currency"]), row["state"], row["count"],
                format(row["requested_amount"], ".6f")])
        return request.make_response(output.getvalue().encode("utf-8-sig"), headers=[
            ("Content-Type", "text/csv; charset=utf-8"),
            ("Content-Disposition", 'attachment; filename="business-voucher-activity.csv"'),
            ("Cache-Control", "private, no-store"), ("X-Content-Type-Options", "nosniff"),
        ])

    @http.route("/vouchers/business/view/<int:rid>/batch/preview", type="http", auth="user", methods=["POST"], csrf=True)
    def batch_preview(self, rid, company_id, **kwargs):
        cid = optional_id(company_id)
        plan = self._service()._settlement_batch_preview(cid, rid, batch_form_ids())
        response = request.render("matjari_vouchers.voucher_batch_preview", {
            "plan": plan, "cid": cid, "confirm_url": "/vouchers/business/view/%s/batch/confirm" % rid,
            "back_url": "/vouchers/business/view/%s?company_id=%s" % (rid, cid)})
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    @http.route("/vouchers/business/view/<int:rid>/batch/confirm", type="http", auth="user", methods=["POST"], csrf=True)
    def batch_confirm(self, rid, company_id, revision, confirmed=None, **kwargs):
        cid = optional_id(company_id)
        self._service()._settlement_batch_confirm(cid, rid, optional_id(revision),
                                                  batch_form_allocations(), confirmed == "yes")
        return self._back(cid, rid)

    @http.route("/vouchers/business/view/<int:rid>/cross/confirm", type="http", auth="user", methods=["POST"], csrf=True)
    def cross_confirm(self, rid, company_id, revision, invoice_id, token, confirmed=None, **kwargs):
        cid = optional_id(company_id)
        self._service()._cross_confirm(cid, rid, optional_id(revision), optional_id(invoice_id),
                                       token, confirmed == "yes")
        return self._back(cid, rid)

import base64
import csv
import io
from uuid import uuid4

from odoo import fields, http
from odoo.exceptions import AccessError, ValidationError
from odoo.http import request

from odoo.addons.matjari_merchant_accounts.models.merchant import record_id


def voucher_label(value):
    """Localize enum codes for display only. Form values remain stable."""
    if not (request.env.lang or "").startswith("ar"):
        return value
    return {
        "pending": "قيد المراجعة", "confirmed": "بانتظار المحاسب", "accepted": "معتمد",
        "recipient_recorded": "سجّل المستلم الدفعة", "rejected": "مرفوض", "withdrawn": "مسحوب",
        "cancelled": "ملغى", "receipt": "قبض", "disbursement": "صرف",
        "cash": "نقدي", "bank": "تحويل بنكي", "other": "أخرى",
        "incoming": "وارد", "outgoing": "صادر", "linked": "مرتبط بدفعة",
        "unlinked": "غير مرتبط بدفعة", "needs_review": "يحتاج إلى مراجعة",
        "both_recorded": "سجّل الطرفان الدفعة", "incomplete": "غير مكتمل",
        "none": "لا يوجد", "agreed": "تم الاتفاق", "resolved": "تمت المعالجة",
        "reversed": "قيد معكوس", "paid": "مدفوع", "in_process": "قيد المعالجة",
        "draft": "مسودة", "posted": "مرحّل",
    }.get(value, value)


def batch_form_ids():
    values = request.httprequest.form.getlist("invoice_ids")
    if not 1 <= len(values) <= 20:
        raise ValidationError("Select one to twenty invoices.")
    return [optional_id(value) for value in values]


def batch_form_allocations():
    ids = batch_form_ids()
    amounts = request.httprequest.form.getlist("amounts")
    if len(ids) != len(amounts):
        raise ValidationError("Invalid allocation form.")
    return [{"invoice_id": iid, "amount": amount} for iid, amount in zip(ids, amounts)]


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
        values = dict(values, voucher_label=voucher_label)
        response = request.render("matjari_vouchers." + template, values)
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    @http.route("/vouchers", type="http", auth="user", methods=["GET"])
    def home(self, **kwargs):
        user = request.env.user
        account_service = request.env["matjari.merchant.account"].with_context({})
        companies = []
        if user._is_internal():
            for company in user.company_ids:
                try:
                    self._service()._party_domain(company.id)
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
        finance = side == "merchant" and request.env.user.has_group("account.group_account_manager")
        approval = None
        if finance and (voucher.state == "confirmed" or (voucher.state == "pending" and voucher.proposer_side == "customer")):
            try:
                approval = service._approval_options(voucher_id, cid)
            except (AccessError, ValidationError):
                # Historical or suspended relationships may still be readable.
                pass
        return self._page("voucher_detail", {"row": voucher._summary(), "side": side, "cid": cid or "",
                          "finance": finance, "approval": approval,
                          "allocations": service._settlement_history(voucher_id, cid),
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

    @http.route("/vouchers/new", type="http", auth="user", methods=["GET"])
    def new(self, company_id=None, account_id=None, before_id=None, **kwargs):
        cid = optional_id(company_id)
        aid = optional_id(account_id)
        service = self._service()
        service._party_domain(cid)
        if aid is None:
            accounts = request.env["matjari.merchant.account"].with_context({})._list(
                company_id=cid, before_id=optional_id(before_id), state="active")
            return self._page("voucher_choose_account", {"rows": accounts["rows"],
                "cursor": accounts["next_before_id"], "cid": cid or ""})
        _, account = service._relationship(aid, cid)
        currencies = service._currencies(aid, cid)
        return self._page("voucher_new", {"account": account._summary(merchant=cid is not None),
            "currencies": currencies["rows"], "default_currency": currencies["company_currency_id"],
            "cid": cid or "", "key": uuid4().hex, "today": fields.Date.to_string(fields.Date.today())})

    @http.route("/vouchers/new", type="http", auth="user", methods=["POST"], csrf=True)
    def submit(self, account_id, request_key, kind, currency_id, amount, payment_date,
               method, company_id=None, reference="", note="", **kwargs):
        cid = optional_id(company_id)
        row = self._service()._submit(optional_id(account_id), request_key, kind, optional_id(currency_id),
            amount, payment_date, method, reference, note, cid)
        return request.redirect("/vouchers/view/%s?company_id=%s" % (row["id"], cid or ""), code=303)

    @http.route("/vouchers/view/<int:voucher_id>/counter", type="http", auth="user", methods=["GET"])
    def counter(self, voucher_id, company_id=None, **kwargs):
        cid = optional_id(company_id)
        service = self._service()
        side, voucher = service._get(voucher_id, cid)
        if voucher.state != "pending" or side == voucher.proposer_side:
            raise AccessError("Only the reviewing side may propose a change.")
        row = voucher._summary()
        return self._page("voucher_counter", {"row": row, "cid": cid or "",
            "currencies": service._currencies(row["account_id"], cid)["rows"],
            "amount_text": format(row["amount"], ".6f").rstrip("0").rstrip(".")})

    @http.route("/vouchers/view/<int:voucher_id>/counter", type="http", auth="user", methods=["POST"], csrf=True)
    def counter_submit(self, voucher_id, revision, currency_id, amount, payment_date, method,
                       reason, company_id=None, reference="", note="", **kwargs):
        cid = optional_id(company_id)
        self._service()._decide(voucher_id, optional_id(revision), "counter", cid, reason,
            {"currency_id": optional_id(currency_id), "amount": amount, "payment_date": payment_date,
             "method": method, "reference": reference, "note": note})
        return request.redirect("/vouchers/view/%s?company_id=%s" % (voucher_id, cid or ""), code=303)

    @http.route("/vouchers/view/<int:voucher_id>/proof/<int:proof_id>", type="http", auth="user", methods=["GET"])
    def proof_download(self, voucher_id, proof_id, company_id=None, **kwargs):
        proof = self._service()._proof_content(voucher_id, proof_id, optional_id(company_id))
        extension = "png" if proof["mime"] == "image/png" else "jpg"
        return request.make_response(base64.b64decode(proof["data"], validate=True), headers=[
            ("Content-Type", proof["mime"]), ("Cache-Control", "private, no-store"),
            ("X-Content-Type-Options", "nosniff"),
            ("Content-Disposition", 'attachment; filename="proof-%s.%s"' % (proof_id, extension))])

    @http.route("/vouchers/view/<int:voucher_id>/proof/add", type="http", auth="user", methods=["POST"], csrf=True)
    def proof_add(self, voucher_id, revision, company_id=None, **kwargs):
        cid = optional_id(company_id)
        upload = request.httprequest.files.get("proof")
        if not upload:
            raise ValidationError("Choose a proof image.")
        raw = upload.stream.read(2 * 1024 * 1024 + 1)
        if len(raw) > 2 * 1024 * 1024:
            raise ValidationError("Image proof must be at most 2 MiB.")
        self._service()._attach_proof(voucher_id, optional_id(revision), base64.b64encode(raw).decode("ascii"), cid)
        return request.redirect("/vouchers/view/%s?company_id=%s" % (voucher_id, cid or ""), code=303)

    @http.route("/vouchers/report", type="http", auth="user", methods=["GET"])
    def activity_report(self, company_id=None, start_date=None, end_date=None, **kwargs):
        cid = optional_id(company_id)
        today = fields.Date.today()
        start_date = start_date or today.replace(day=1).isoformat()
        end_date = end_date or today.isoformat()
        report = self._service()._activity_report(start_date, end_date, cid)
        return self._page("voucher_activity_report", {"report": report, "cid": cid or ""})

    @http.route("/vouchers/view/<int:voucher_id>/finance", type="http", auth="user", methods=["GET"])
    def finance(self, voucher_id, company_id=None, before_id=None, **kwargs):
        cid = optional_id(company_id)
        service = self._service()
        side, voucher = service._get(voucher_id, cid)
        if side != "merchant":
            raise AccessError("Merchant accountant required.")
        service._require_finance()
        row = voucher._summary()
        settlement = None
        if row["state"] == "accepted" and row["cancellation_state"] not in ("pending", "agreed", "resolved"):
            if row["payment_status"] == "linked" and row["kind"] == "receipt":
                try:
                    settlement = service._settlement_options(voucher_id, cid, optional_id(before_id))
                except ValidationError:
                    # Complex reconciliations belong in native accounting.
                    settlement = None
        cross = None
        if settlement is not None and voucher.company_id.matjari_voucher_foreign_currency_enabled:
            try:
                cross = service._cross_options(voucher_id, cid, optional_id(kwargs.get("cross_before_id")))
            except (AccessError, ValidationError):
                pass
        return self._page("voucher_finance", {"row": row, "cid": cid, "settlement": settlement, "cross": cross})

    @http.route("/vouchers/view/<int:voucher_id>/finance", type="http", auth="user", methods=["POST"], csrf=True)
    def finance_submit(self, voucher_id, revision, operation, company_id=None,
                       target_id=None, confirmed=None, expected_amount=None, **kwargs):
        cid = optional_id(company_id)
        rev = optional_id(revision)
        target = optional_id(target_id)
        if confirmed != "yes":
            raise ValidationError("Explicit accounting confirmation required.")
        service = self._service()
        if operation == "settle":
            service._settle_invoice(voucher_id, rev, cid, target, True, expected_amount)
        else:
            raise ValidationError("Unsupported accounting operation.")
        return request.redirect("/vouchers/view/%s/finance?company_id=%s" % (voucher_id, cid or ""), code=303)

    @http.route("/vouchers/view/<int:voucher_id>/approve", type="http", auth="user", methods=["POST"], csrf=True)
    def approve_and_record(self, voucher_id, revision, company_id=None, confirmed=None,
                           method_line_id=None, payment_id=None, **kwargs):
        cid = optional_id(company_id)
        self._service()._approve_and_record(
            voucher_id, optional_id(revision), cid, confirmed == "yes",
            optional_id(method_line_id), optional_id(payment_id))
        return request.redirect("/vouchers/view/%s?company_id=%s" % (voucher_id, cid or ""), code=303)

    def _native_payment_for(self, voucher_id, company_id):
        cid = optional_id(company_id)
        service = self._service()
        side, voucher = service._get(voucher_id, cid)
        if side != "merchant":
            raise AccessError("Merchant accountant required.")
        service._require_finance()
        payment = service._native_env(voucher)["account.payment"].search([
            ("id", "=", voucher.payment_id.id), ("company_id", "=", voucher.company_id.id)], limit=1)
        if not payment or payment._matjari_voucher().id != voucher.id:
            raise AccessError("Native payment unavailable.")
        return voucher, payment

    @http.route("/vouchers/view/<int:voucher_id>/native", type="http", auth="user", methods=["GET"])
    def native_payment(self, voucher_id, company_id=None, **kwargs):
        _, payment = self._native_payment_for(voucher_id, company_id)
        return request.redirect("/odoo/customer-payments/%s" % payment.id)

    @http.route("/vouchers/view/<int:voucher_id>/native/receipt", type="http", auth="user", methods=["GET"])
    def native_receipt(self, voucher_id, company_id=None, **kwargs):
        voucher, payment = self._native_payment_for(voucher_id, company_id)
        if voucher.state != "accepted" or voucher._payment_status() != "linked":
            raise ValidationError("A currently valid posted native payment is required.")
        # Reuse the exact report action called by Odoo's own Print Receipt button.
        pdf, kind = payment.env["ir.actions.report"]._render_qweb_pdf(
            "account.action_report_payment_receipt", [payment.id])
        if kind != "pdf" or not pdf.startswith(b"%PDF"):
            raise ValidationError("Native PDF renderer unavailable.")
        return request.make_response(pdf, headers=[
            ("Content-Type", "application/pdf"),
            ("Content-Disposition", 'attachment; filename="odoo-payment-%s.pdf"' % payment.id),
            ("Cache-Control", "private, no-store"), ("X-Content-Type-Options", "nosniff"),
        ])

    @http.route("/vouchers/report/csv", type="http", auth="user", methods=["GET"])
    def activity_report_csv(self, start_date, end_date, company_id=None, **kwargs):
        report = self._service()._activity_report(start_date, end_date, optional_id(company_id))
        output = io.StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow(["basis", "start_date", "end_date", "currency", "kind", "state", "count", "requested_amount"])
        for row in report["rows"]:
            # Only bounded system selection values, ISO dates and numeric aggregates;
            # still neutralize spreadsheet formula prefixes in configured currency names.
            currency = row["currency"]
            if currency.lstrip().startswith(("=", "+", "-", "@")) or currency.startswith(("\t", "\r", "\n")):
                currency = "'" + currency
            writer.writerow([report["basis"], start_date, end_date, currency, row["kind"],
                             row["state"], row["count"], format(row["requested_amount"], ".6f")])
        return request.make_response(output.getvalue().encode("utf-8-sig"), headers=[
            ("Content-Type", "text/csv; charset=utf-8"),
            ("Content-Disposition", 'attachment; filename="voucher-activity.csv"'),
            ("Cache-Control", "private, no-store"), ("X-Content-Type-Options", "nosniff"),
        ])

    @http.route("/vouchers/view/<int:voucher_id>/batch/preview", type="http", auth="user", methods=["POST"], csrf=True)
    def batch_preview(self, voucher_id, company_id, **kwargs):
        cid = optional_id(company_id)
        service = self._service()
        plan = service._settlement_batch_preview(voucher_id, cid, batch_form_ids())
        return self._page("voucher_batch_preview", {"plan": plan, "cid": cid,
            "confirm_url": "/vouchers/view/%s/batch/confirm" % voucher_id,
            "back_url": "/vouchers/view/%s/finance?company_id=%s" % (voucher_id, cid)})

    @http.route("/vouchers/view/<int:voucher_id>/batch/confirm", type="http", auth="user", methods=["POST"], csrf=True)
    def batch_confirm(self, voucher_id, company_id, revision, confirmed=None, **kwargs):
        cid = optional_id(company_id)
        self._service()._settlement_batch_confirm(voucher_id, optional_id(revision), cid,
                                                  batch_form_allocations(), confirmed == "yes")
        return request.redirect("/vouchers/view/%s/finance?company_id=%s" % (voucher_id, cid), code=303)

    @http.route("/vouchers/view/<int:voucher_id>/cross/confirm", type="http", auth="user", methods=["POST"], csrf=True)
    def cross_confirm(self, voucher_id, company_id, revision, invoice_id, token, confirmed=None, **kwargs):
        cid = optional_id(company_id)
        self._service()._cross_confirm(voucher_id, optional_id(revision), cid,
                                       optional_id(invoice_id), token, confirmed == "yes")
        return request.redirect("/vouchers/view/%s/finance?company_id=%s" % (voucher_id, cid), code=303)

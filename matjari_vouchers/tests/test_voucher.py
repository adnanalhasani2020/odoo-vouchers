from datetime import timedelta
from unittest.mock import patch
import base64
import io

from PIL import Image

from odoo import Command, fields, SUPERUSER_ID
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install", "matjari_vouchers")
class TestVoucherWorkflow(TransactionCase):
    def setUp(self):
        super().setUp()
        self.company = self.env.company
        self.accounts = self.env["matjari.merchant.account"]
        self.service = self.env["matjari.voucher.request"]
        self.accounts._set_directory(self.company.id, True)
        self.company.matjari_notify_accounts = False
        portal = self.env.ref("base.group_portal")
        self.customer = self.env["res.users"].create({
            "name": "Voucher test customer", "login": "voucher-test-customer",
            "group_ids": [Command.set([portal.id])],
        })
        self.stranger = self.env["res.users"].create({
            "name": "Voucher test stranger", "login": "voucher-test-stranger",
            "group_ids": [Command.set([portal.id])],
        })
        self.env["matjari.phone.identity"].sudo()._bind(self.customer, "+967700009811", "sms")
        self.env["matjari.phone.identity"].sudo()._bind(self.stranger, "+967700009812", "sms")
        aid = self.accounts.with_user(self.customer)._request(self.company.id)["id"]
        self.accounts._act(aid, "accept", self.company.id, 1)
        self.aid = aid
        self.client = self.service.with_user(self.customer)
        self.values = {"kind": "receipt", "currency_id": self.company.currency_id.id,
                       "amount": "100", "payment_date": fields.Date.to_string(fields.Date.today()),
                       "method": "cash", "reference": "TEST", "note": ""}

    def _submit(self):
        return self.client._submit(self.aid, "voucher-test-key-0001", **self.values)

    def _confirmed_request(self):
        row = self.service._submit(self.aid, "voucher-test-merchant-confirm", company_id=self.company.id, **self.values)
        return self.client._decide(row["id"], 1, "accept")

    def test_idempotency_and_no_automatic_posting(self):
        payments = self.env["account.payment"].sudo().search_count([])
        moves = self.env["account.move"].sudo().search_count([])
        first = self._submit()
        self.assertEqual(first["id"], self._submit()["id"])
        with self.assertRaises(ValidationError):
            self.client._submit(self.aid, "voucher-test-key-0001", **dict(self.values, amount="200"))
        with self.assertRaises(AccessError):
            self.client._decide(first["id"], 1, "accept")
        with self.assertRaises(AccessError):
            self.service._decide(first["id"], 1, "accept", self.company.id)
        self.assertEqual(self.client._detail(first["id"])["state"], "pending")
        confirmed = self._confirmed_request()
        self.assertEqual(confirmed["state"], "confirmed")
        self.assertEqual(confirmed["payment_status"], "unlinked")
        self.assertEqual(payments, self.env["account.payment"].sudo().search_count([]))
        self.assertEqual(moves, self.env["account.move"].sudo().search_count([]))
        with self.assertRaises(AccessError):
            self.service._decide(first["id"], 1, "accept", self.company.id)

    def test_submission_status_is_read_only_and_scoped(self):
        key = "voucher-test-key-0001"
        self.assertEqual(self.client._submission_status(self.aid, key),
                         {"found": False, "voucher": None})
        row = self._submit()
        before = self.client._history(row["id"])
        result = self.client._submission_status(self.aid, key)
        self.assertTrue(result["found"])
        self.assertEqual(result["voucher"]["id"], row["id"])
        self.assertEqual(self.client._history(row["id"]), before)
        self.assertFalse(self.service._submission_status(
            self.aid, key, self.company.id)["found"])
        with self.assertRaises(AccessError):
            self.service.with_user(self.stranger)._submission_status(self.aid, key)
        with self.assertRaises(ValidationError):
            self.client._submission_status(self.aid, key, original_id=row["id"])
        with self.assertRaises(ValidationError):
            self.client._submission_status(self.aid, "bad")
        self.accounts._act(self.aid, "suspend", self.company.id, 2)
        self.assertEqual(self.client._submission_status(self.aid, key)["voucher"]["id"], row["id"])

    def test_counter_and_audit(self):
        row = self._submit()
        proposal = dict(self.values, amount="200")
        proposal.pop("kind")
        counter = self.service._decide(row["id"], 1, "counter", self.company.id, "Corrected amount", proposal)
        self.assertEqual(counter["proposer_side"], "merchant")
        self.assertEqual(counter["revision"], 2)
        with self.assertRaises(AccessError):
            self.service._decide(row["id"], 2, "accept", self.company.id)
        accepted = self.client._decide(row["id"], 2, "accept")
        self.assertEqual(accepted["amount"], 200)
        self.assertEqual(accepted["state"], "confirmed")
        rows = self.client._history(row["id"])["rows"]
        self.assertEqual([x["action"] for x in rows], ["accept", "counter", "submit"])
        self.assertEqual([x["snapshot"]["amount"] for x in rows], [200, 200, 100])

    def test_scoped_access_and_raw_orm_denial(self):
        row = self._submit()
        stranger = self.service.with_user(self.stranger)
        self.assertFalse(stranger._list_requests()["rows"])
        for method in (stranger._detail, stranger._history):
            with self.assertRaises(AccessError):
                method(row["id"])
        with self.assertRaises(AccessError):
            stranger._decide(row["id"], 1, "withdraw")
        with self.assertRaises(AccessError):
            self.client.browse(row["id"]).read(["state"])
        with self.assertRaises(AccessError):
            self.client.browse(row["id"]).write({"state": "accepted"})
        with self.assertRaises(AccessError):
            self.client._list_requests(company_id=self.company.id)
        self.assertIn(self.company.currency_id.id,
                      [x["id"] for x in self.client._currencies(self.aid)["rows"]])

    def test_suspend_prevents_acceptance(self):
        row = self._submit()
        self.accounts._act(self.aid, "suspend", self.company.id, 2)
        with self.assertRaises(AccessError):
            self.service._approve_and_record(row["id"], 1, self.company.id, True, payment_id=1)
        self.assertEqual(self.client._decide(row["id"], 1, "withdraw")["state"], "withdrawn")

    def test_merchant_origin_disbursement(self):
        row = self.service._submit(self.aid, "voucher-test-merchant-1",
                                   company_id=self.company.id, **dict(self.values, kind="disbursement"))
        with self.assertRaises(AccessError):
            self.service._decide(row["id"], 1, "accept", self.company.id)
        self.assertEqual(self.client._decide(row["id"], 1, "reject", reason="Not received")["state"], "rejected")

    def test_unrelated_payment_cannot_link(self):
        row = self._submit()
        with self.assertRaises(AccessError):
            self.client._approve_and_record(row["id"], 1, None, True, payment_id=2147483647)
        with self.assertRaises(AccessError):
            self.service._approve_and_record(row["id"], 1, self.company.id, True, payment_id=2147483647)

    def test_proof_is_scoped_and_revisioned(self):
        row = self._submit()
        buffer = io.BytesIO()
        Image.new("RGB", (2, 2), "white").save(buffer, format="PNG")
        data = base64.b64encode(buffer.getvalue()).decode("ascii")
        with self.assertRaises(ValidationError):
            self.client._attach_proof(row["id"], 1, "not-base64")
        with self.assertRaises(AccessError):
            self.service._attach_proof(row["id"], 1, data, self.company.id)
        result = self.client._attach_proof(row["id"], 1, data)
        proof = result["proof"]
        self.assertEqual(result["voucher"]["revision"], 2)
        self.assertEqual(self.service._proofs(row["id"], self.company.id)["rows"][0]["id"], proof["id"])
        self.assertEqual(self.client._proof_content(row["id"], proof["id"])["data"], data)
        with self.assertRaises(AccessError):
            self.service.with_user(self.stranger)._proof_content(row["id"], proof["id"])
        with self.assertRaises(AccessError):
            self.env["matjari.voucher.proof"].with_user(self.customer).browse(proof["id"]).read(["data"])
        with self.assertRaises(ValidationError):
            self.client._attach_proof(row["id"], 2, data)
        with self.assertRaises(ValidationError):
            self.service._approve_and_record(row["id"], 1, self.company.id, True, payment_id=1)
        with self.assertRaises(AccessError):
            self.service._decide(row["id"], 2, "accept", self.company.id)
        self.assertEqual(self.client._detail(row["id"])["revision"], 2)

    def test_cancellation_requires_other_side(self):
        row = self._confirmed_request()
        row = self.client._cancel_request(row["id"], 2, "Wrong transfer")
        self.assertEqual(row["cancellation_state"], "pending")
        with self.assertRaises(AccessError):
            self.client._cancel_decide(row["id"], 3, True)
        with self.assertRaises(ValidationError):
            self.service._approve_and_record(row["id"], 3, self.company.id, True, payment_id=1)
        with self.assertRaises(ValidationError):
            self.service._approve_and_record(row["id"], 3, self.company.id, True, method_line_id=1)
        row = self.service._cancel_decide(row["id"], 3, True, company_id=self.company.id)
        self.assertEqual(row["state"], "cancelled")
        self.assertEqual(row["cancellation_state"], "resolved")
        self.assertEqual(row["payment_status"], "unlinked")

    def test_posting_disabled_and_explicit_confirmation(self):
        row = self._submit()
        self.company.matjari_voucher_posting_enabled = False
        with self.assertRaises(ValidationError):
            self.service._approve_and_record(row["id"], 1, self.company.id, False, method_line_id=1)
        with self.assertRaises(AccessError):
            self.service._approve_and_record(row["id"], 1, self.company.id, True, method_line_id=1)
        with self.assertRaises(AccessError):
            self.client._approve_and_record(row["id"], 1, None, True, method_line_id=1)
        self.assertEqual(self.client._detail(row["id"])["payment_status"], "unlinked")

    def test_cancellation_reject_and_retry(self):
        row = self._confirmed_request()
        row = self.service._cancel_request(row["id"], 2, "Mistake", self.company.id)
        with self.assertRaises(ValidationError):
            self.client._cancel_decide(row["id"], 3, False)
        row = self.client._cancel_decide(row["id"], 3, False, "Verified")
        self.assertEqual(row["cancellation_state"], "rejected")
        row = self.client._cancel_request(row["id"], 4, "New information")
        self.assertEqual(row["cancellation_state"], "pending")

    def _cash_method(self):
        accounts = self.env["account.account"].with_company(self.company)
        receivable = accounts.create({
            "name": "Voucher test receivable", "code": "VTESTREC",
            "account_type": "asset_receivable", "reconcile": True,
            "company_ids": [Command.set([self.company.id])],
        })
        cash = accounts.create({
            "name": "Voucher test cash", "code": "VTESTCASH", "account_type": "asset_cash",
            "company_ids": [Command.set([self.company.id])],
        })
        self.customer.partner_id.with_company(self.company).property_account_receivable_id = receivable
        journal = self.env["account.journal"].create({
            "name": "Voucher test cash journal", "code": "VTC", "type": "cash",
            "company_id": self.company.id, "default_account_id": cash.id,
        })
        line = journal.inbound_payment_method_line_ids.filtered(lambda l: l.code == "manual")
        self.assertEqual(len(line), 1)
        line.payment_account_id = cash
        return line

    def test_native_post_and_cancel_resolution(self):
        line = self._cash_method()
        self.company.matjari_voucher_posting_enabled = True
        row = self._submit()
        options = self.service._approval_options(row["id"], self.company.id)["posting"]
        self.assertIn(line.id, [x["method_line_id"] for x in options["rows"]])
        row = self.service._approve_and_record(row["id"], 1, self.company.id, True, method_line_id=line.id)
        self.assertEqual(row["payment_status"], "linked")
        payment = self.env["account.payment"].browse(row["payment_id"])
        self.assertEqual(payment.move_id.state, "posted")
        self.assertEqual(payment.amount, 100)
        self.assertEqual(payment.partner_id, self.customer.partner_id)
        with self.assertRaises(ValidationError):
            self.service._approve_and_record(row["id"], 3, self.company.id, True, method_line_id=line.id)
        second = self.client._submit(self.aid, "voucher-test-key-0002", **self.values)
        candidates = self.service._approval_options(second["id"], self.company.id)["candidates"]
        self.assertTrue(any(x["id"] == payment.id and x["already_linked"] for x in candidates["rows"]))
        with self.assertRaises(ValidationError):
            self.service._approve_and_record(second["id"], 1, self.company.id, True, method_line_id=line.id)
        row = self.client._cancel_request(row["id"], 3, "Correction needed")
        row = self.service._cancel_decide(row["id"], 4, True, company_id=self.company.id)
        self.assertEqual(row["cancellation_state"], "agreed")
        self.assertEqual(payment.move_id.state, "posted")
        with self.assertRaises(ValidationError):
            self.service._cancel_resolve(row["id"], 5, self.company.id, "Not yet canceled")
        payment.action_cancel()
        row = self.service._cancel_resolve(row["id"], 5, self.company.id, "Native cancellation checked")
        self.assertEqual(row["state"], "cancelled")
        self.assertEqual(row["payment_status"], "cancelled")
        self.assertEqual(row["payment_id"], payment.id)

    def test_inbox_filters_and_counts(self):
        row = self._submit()
        self.assertEqual(self.client._counts()["awaiting_my_review"], 0)
        self.assertEqual(self.service._counts(self.company.id)["awaiting_my_review"], 1)
        self.assertEqual(self.client._list_requests(direction="outgoing", kind="receipt", query="TEST")["rows"][0]["id"], row["id"])
        self.assertFalse(self.client._list_requests(direction="incoming")["rows"])
        self.assertFalse(self.client._list_requests(kind="disbursement")["rows"])
        self.assertTrue(self.service._list_requests(company_id=self.company.id)["rows"][0]["awaiting_my_review"])
        self.assertEqual(self.service.with_user(self.stranger)._counts()["total"], 0)
        row = self._confirmed_request()
        self.assertEqual(self.service._counts(self.company.id)["awaiting_accounting"], 1)
        row = self.client._cancel_request(row["id"], 2, "Correction")
        self.assertEqual(self.service._counts(self.company.id)["awaiting_my_cancellation_decision"], 1)
        with self.assertRaises(AccessError):
            self.service._cancel_withdraw(row["id"], 3, self.company.id)
        row = self.client._cancel_withdraw(row["id"], 3)
        self.assertEqual(row["cancellation_state"], "withdrawn")
        self.assertEqual(self.service._counts(self.company.id)["awaiting_my_cancellation_decision"], 0)

    def test_replacement_needs_fresh_consent(self):
        row = self._confirmed_request()
        row = self.client._cancel_request(row["id"], 2, "Incorrect amount")
        row = self.service._cancel_decide(row["id"], 3, True, company_id=self.company.id)
        replacement = self.client._replace_cancelled(
            row["id"], 4, "voucher-replacement-001", self.company.currency_id.id,
            "200", self.values["payment_date"], "cash")
        self.assertEqual(replacement["replaces_id"], row["id"])
        self.assertEqual(replacement["state"], "pending")
        self.assertEqual(replacement["payment_status"], "unlinked")
        original = self.client._detail(row["id"])
        self.assertEqual(original["replacement_id"], replacement["id"])
        self.assertEqual(original["amount"], 100)
        retry = self.client._replace_cancelled(row["id"], 4, "voucher-replacement-001",
            self.company.currency_id.id, "200", self.values["payment_date"], "cash")
        self.assertEqual(retry["id"], replacement["id"])
        with self.assertRaises(ValidationError):
            self.client._replace_cancelled(row["id"], 4, "voucher-replacement-001",
                self.company.currency_id.id, "201", self.values["payment_date"], "cash")
        with self.assertRaises(ValidationError):
            self.client._replace_cancelled(
                row["id"], original["revision"], "voucher-replacement-002",
                self.company.currency_id.id, "300", self.values["payment_date"], "cash")
        with self.assertRaises(AccessError):
            self.client._decide(replacement["id"], replacement["revision"], "accept")
        with self.assertRaises(AccessError):
            self.service._decide(replacement["id"], replacement["revision"], "accept", self.company.id)
        self.assertEqual(self.client._detail(replacement["id"])["state"], "pending")

    def test_cash_native_reversal(self):
        line = self._cash_method()
        self.company.matjari_voucher_posting_enabled = True
        row = self._submit()
        row = self.service._approve_and_record(row["id"], 1, self.company.id, True, method_line_id=line.id)
        payment = self.env["account.payment"].browse(row["payment_id"])
        row = self.client._cancel_request(row["id"], 3, "Incorrect posting")
        row = self.service._cancel_decide(row["id"], 4, True, company_id=self.company.id)
        with self.assertRaises(ValidationError):
            self.service._create_reversal(row["id"], 5, self.company.id, False, "Correction")
        with self.assertRaises(AccessError):
            self.client._create_reversal(row["id"], 5, None, True, "Correction")
        row = self.service._create_reversal(row["id"], 5, self.company.id, True, "Correction")
        reversal = self.env["account.move"].browse(row["reversal_move_id"])
        self.assertEqual(reversal.state, "posted")
        self.assertEqual(reversal.reversed_entry_id, payment.move_id)
        self.assertEqual(payment.move_id.state, "posted")
        self.assertEqual(row["payment_status"], "reversed")
        self.assertEqual(row["state"], "cancelled")
        self.assertEqual(row["payment_id"], payment.id)
        with self.assertRaises(ValidationError):
            self.service._create_reversal(row["id"], 6, self.company.id, True, "Duplicate")
        self.assertEqual(self.client._detail(row["id"])["payment_status"], "reversed")

    def test_report_authorization(self):
        row = self._submit()
        report = self.env["report.matjari_vouchers.voucher_document"]
        result = report.with_user(self.customer)._get_report_values([row["id"]], data={"row": {"amount": 999}})
        self.assertEqual(result["row"]["amount"], 100)
        with self.assertRaises(AccessError):
            report.with_user(self.stranger)._get_report_values([row["id"]])
        with self.assertRaises(AccessError):
            report.with_user(self.customer)._get_report_values([row["id"]], data={"company_id": self.company.id})
        with self.assertRaises(AccessError):
            report.with_user(self.customer)._get_report_values([row["id"], row["id"]])

    def test_reviewer_cannot_post_or_link(self):
        reviewer = self.env["res.users"].create({
            "name": "Voucher reviewer", "login": "voucher-reviewer-test",
            "company_id": self.company.id, "company_ids": [Command.set([self.company.id])],
            "group_ids": [Command.set([self.env.ref("base.group_user").id])],
        })
        self.company.matjari_account_manager_ids = [Command.link(reviewer.id)]
        scoped = self.service.with_user(reviewer)
        row = self._submit()
        with self.assertRaises(AccessError):
            scoped._detail(row["id"], self.company.id)
        self.company.matjari_voucher_reviewer_ids = [Command.link(reviewer.id)]
        self.assertFalse(reviewer.with_user(reviewer).has_group("account.group_account_manager"))
        with self.assertRaises(AccessError):
            scoped._decide(row["id"], 1, "accept", self.company.id)
        self.assertEqual(scoped._detail(row["id"], self.company.id)["state"], "pending")
        for call in (
            lambda: scoped._approval_options(row["id"], self.company.id),
            lambda: scoped._approve_and_record(row["id"], 1, self.company.id, True, method_line_id=1),
            lambda: scoped._approve_and_record(row["id"], 1, self.company.id, True, payment_id=1),
            lambda: scoped._settlement_options(row["id"], self.company.id),
            lambda: scoped._cancel_resolve(row["id"], 1, self.company.id, "test"),
            lambda: scoped._create_reversal(row["id"], 1, self.company.id, True, "test"),
        ):
            with self.assertRaises(AccessError):
                call()
        self.company.matjari_account_manager_ids = [Command.unlink(reviewer.id)]
        with self.assertRaises(AccessError):
            scoped._detail(row["id"], self.company.id)

    def test_activity_report_scope(self):
        row = self._submit()
        day = self.values["payment_date"]
        report = self.client._activity_report(day, day)
        self.assertFalse(report["accounting_totals"])
        self.assertEqual(report["rows"][0]["count"], 1)
        self.assertEqual(report["rows"][0]["requested_amount"], 100)
        self.assertFalse(self.service.with_user(self.stranger)._activity_report(day, day)["rows"])
        with self.assertRaises(ValidationError):
            self.client._activity_report("2020-01-01", day)
        self._confirmed_request()
        self.assertEqual({x["state"] for x in self.client._activity_report(day, day)["rows"]}, {"pending", "confirmed"})

    def test_native_invoice_partial_settlement(self):
        line = self._cash_method()
        self.company.matjari_voucher_posting_enabled = True
        accounts = self.env["account.account"].with_company(self.company)
        revenue = accounts.create({
            "name": "Voucher test revenue", "code": "VTESTREV", "account_type": "income",
            "company_ids": [Command.set([self.company.id])],
        })
        journal = self.env["account.journal"].create({
            "name": "Voucher test sales", "code": "VTS", "type": "sale",
            "company_id": self.company.id, "default_account_id": revenue.id,
        })
        invoice = self.env["account.move"].create({
            "move_type": "out_invoice", "partner_id": self.customer.partner_id.id,
            "company_id": self.company.id, "journal_id": journal.id,
            "invoice_date": fields.Date.today(), "currency_id": self.company.currency_id.id,
            "invoice_line_ids": [Command.create({
                "name": "Test service", "quantity": 1, "price_unit": 150,
                "account_id": revenue.id, "tax_ids": [Command.clear()],
            })],
        })
        invoice.action_post()
        row = self._submit()
        row = self.service._approve_and_record(row["id"], 1, self.company.id, True, method_line_id=line.id)
        options = self.service._settlement_options(row["id"], self.company.id)
        self.assertEqual(options["available"], 100)
        self.assertIn(invoice.id, [i["invoice_id"] for i in options["rows"]])
        with self.assertRaises(AccessError):
            self.client._settle_invoice(row["id"], 3, None, invoice.id, True)
        with self.assertRaises(ValidationError):
            self.service._settle_invoice(row["id"], 3, self.company.id, invoice.id, True, "99")
        result = self.service._settle_invoice(row["id"], 3, self.company.id, invoice.id, True, "100")
        self.assertEqual(result["allocated"], 100)
        self.assertEqual(invoice.amount_residual, 50)
        allocations = self.client._settlement_history(row["id"])
        self.assertEqual(allocations["available"], 0)
        self.assertEqual(allocations["rows"][0]["amount"], 100)
        with self.assertRaises(ValidationError):
            self.service._settle_invoice(row["id"], 4, self.company.id, invoice.id, True)

    def test_approve_and_record_native_receipt_atomic(self):
        line = self._cash_method()
        row = self._submit()
        options = self.service._approval_options(row["id"], self.company.id)
        self.assertIn(line.id, [x["method_line_id"] for x in options["posting"]["rows"]])
        with self.assertRaises(AccessError):
            self.client._approve_and_record(row["id"], 1, None, True, method_line_id=line.id)
        self.company.matjari_voucher_posting_enabled = True
        with self.assertRaises(ValidationError):
            self.service._approve_and_record(row["id"], 1, self.company.id, True, method_line_id=2147483647)
        unchanged = self.client._detail(row["id"])
        self.assertEqual(unchanged["state"], "pending")
        self.assertEqual(unchanged["revision"], 1)
        result = self.service._approve_and_record(row["id"], 1, self.company.id, True, method_line_id=line.id)
        self.assertEqual(result["state"], "accepted")
        self.assertEqual(result["payment_status"], "linked")
        payment = self.env["account.payment"].browse(result["payment_id"])
        self.assertEqual(payment.move_id.state, "posted")
        self.assertEqual(payment.payment_type, "inbound")
        self.assertEqual(payment.partner_id, self.customer.partner_id)
        self.assertEqual(payment.amount, 100)
        self.assertEqual(result["native_payment_number"], payment.name or None)
        self.assertTrue(payment.matjari_has_voucher_request)
        action = payment.action_open_matjari_voucher()
        self.assertIn("/vouchers/view/%s" % row["id"], action["url"])
        with self.assertRaises(AccessError):
            payment.with_user(self.stranger).action_open_matjari_voucher()
        retry = self.service._approve_and_record(row["id"], 1, self.company.id, True, method_line_id=line.id)
        self.assertEqual(retry["payment_id"], payment.id)
        self.assertEqual(retry["revision"], result["revision"])
        with self.assertRaises(ValidationError):
            self.service._approve_and_record(row["id"], 1, self.company.id, True, method_line_id=2147483647)

    def test_approve_links_existing_native_payment_without_duplication(self):
        line = self._cash_method()
        payment = self.env["account.payment"].create({
            "company_id": self.company.id, "partner_id": self.customer.partner_id.id,
            "partner_type": "customer", "payment_type": "inbound",
            "amount": 100, "currency_id": self.company.currency_id.id,
            "date": fields.Date.today(), "journal_id": line.journal_id.id,
            "payment_method_line_id": line.id,
        })
        payment.action_post()
        row = self._submit()
        options = self.service._approval_options(row["id"], self.company.id)
        self.assertTrue(any(x["id"] == payment.id and x["matches"] for x in options["candidates"]["rows"]))
        count = self.env["account.payment"].search_count([])
        result = self.service._approve_and_record(row["id"], 1, self.company.id, True, payment_id=payment.id)
        self.assertEqual(result["payment_id"], payment.id)
        self.assertEqual(self.env["account.payment"].search_count([]), count)

    def test_merchant_proposal_confirmation_then_native_record(self):
        line = self._cash_method()
        self.company.matjari_voucher_posting_enabled = True
        row = self.service._submit(self.aid, "voucher-merchant-pending", company_id=self.company.id, **self.values)
        with self.assertRaises(ValidationError):
            self.service._approve_and_record(row["id"], 1, self.company.id, True, method_line_id=line.id)
        row = self.client._decide(row["id"], 1, "accept")
        self.assertEqual(row["state"], "confirmed")
        self.assertFalse(row["payment_id"])
        row = self.service._approve_and_record(row["id"], 2, self.company.id, True, method_line_id=line.id)
        self.assertEqual(row["state"], "accepted")
        self.assertEqual(row["payment_status"], "linked")

    def test_approve_and_record_native_disbursement(self):
        inbound = self._cash_method()
        outbound = inbound.journal_id.outbound_payment_method_line_ids.filtered(lambda l: l.code == "manual")
        self.assertEqual(len(outbound), 1)
        outbound.payment_account_id = inbound.payment_account_id
        self.company.matjari_voucher_posting_enabled = True
        row = self.client._submit(self.aid, "voucher-outgoing-test-0001",
                                  **dict(self.values, kind="disbursement"))
        result = self.service._approve_and_record(row["id"], 1, self.company.id, True, method_line_id=outbound.id)
        payment = self.env["account.payment"].browse(result["payment_id"])
        self.assertEqual(result["state"], "accepted")
        self.assertEqual(result["payment_status"], "linked")
        self.assertEqual(payment.payment_type, "outbound")
        self.assertEqual(payment.partner_type, "customer")
        self.assertEqual(payment.move_id.state, "posted")
        self.assertEqual(payment.amount, 100)

    def test_pending_reminder_is_scoped_and_sent_once(self):
        self.company.matjari_notify_accounts = False
        self.company.matjari_voucher_reminders_enabled = True
        row = self.service._submit(self.aid, "reminder-test-merchant-01", company_id=self.company.id, **self.values)
        voucher = self.service.sudo().browse(row["id"])
        self.assertTrue(voucher.reminder_due_at)
        self.company.matjari_notify_accounts = True
        self.assertEqual(voucher._reminder_recipients().ids, [self.customer.id])
        voucher.reminder_due_at = fields.Datetime.to_datetime("2000-01-01 00:00:00")
        cron = self.service.with_user(SUPERUSER_ID)
        mail_type = type(self.env["mail.thread"])
        with patch.object(mail_type, "message_notify", autospec=True) as notify:
            cron._cron_voucher_reminders()
            cron._cron_voucher_reminders()
            notify.assert_called_once()
            self.assertEqual(notify.call_args.kwargs["partner_ids"], self.customer.partner_id.ids)
        self.assertFalse(voucher.reminder_due_at)
        self.assertEqual(voucher.revision, 1)
        with self.assertRaises(AccessError):
            self.client._cron_voucher_reminders()

    def test_reminder_opt_out_and_resolved_request(self):
        row = self._submit()
        voucher = self.service.sudo().browse(row["id"])
        self.assertTrue(voucher.reminder_due_at)
        self.assertFalse(voucher._reminder_recipients())
        voucher.reminder_due_at = fields.Datetime.to_datetime("2000-01-01 00:00:00")
        with patch.object(type(self.env["mail.thread"]), "message_notify", autospec=True) as notify:
            self.service.with_user(SUPERUSER_ID)._cron_voucher_reminders()
            notify.assert_not_called()
        self.assertFalse(voucher.reminder_due_at)
        self.client._decide(row["id"], 1, "withdraw")
        self.assertFalse(voucher.reminder_due_at)

    def test_foreign_currency_native_settlement(self):
        company = self.company
        currency = self.env["res.currency"].create({"name": "XQV", "symbol": "QV", "rounding": 0.01})
        today = fields.Date.today()
        invoice_date = today - timedelta(days=10)
        rates = self.env["res.currency.rate"]
        rates.create({"currency_id": currency.id, "company_id": company.root_id.id,
                      "name": invoice_date - timedelta(days=1), "rate": 0.5})
        rates.create({"currency_id": currency.id, "company_id": company.root_id.id,
                      "name": today - timedelta(days=1), "rate": 0.25})
        line = self._cash_method()
        line.journal_id.currency_id = currency
        line.payment_account_id.currency_id = currency
        company.matjari_voucher_posting_enabled = True
        row = self.client._submit(self.aid, "voucher-foreign-test-0001", **dict(self.values, currency_id=currency.id))
        with self.assertRaises(ValidationError):
            self.service._approve_and_record(row["id"], 1, company.id, True, method_line_id=line.id)
        company.matjari_voucher_foreign_currency_enabled = True
        native = self.env["account.account"].with_company(company)
        def account(code, kind):
            return native.create({"name": code, "code": code, "account_type": kind,
                                  "company_ids": [Command.set([company.id])]})
        income = account("VFXREV", "income")
        gain = account("VFXGAIN", "income_other")
        loss = account("VFXLOSS", "expense")
        journals = self.env["account.journal"].with_company(company)
        journal = journals.create({"name": "Foreign voucher sales", "code": "VFXS", "type": "sale",
                                   "company_id": company.id, "default_account_id": income.id})
        exchange = journals.create({"name": "Foreign voucher exchange", "code": "VFXE",
                                    "type": "general", "company_id": company.id})
        company.write({"currency_exchange_journal_id": exchange.id,
                       "income_currency_exchange_account_id": gain.id,
                       "expense_currency_exchange_account_id": loss.id})
        invoice = self.env["account.move"].with_company(company).create({
            "move_type": "out_invoice", "partner_id": self.customer.partner_id.id,
            "company_id": company.id, "journal_id": journal.id, "invoice_date": invoice_date,
            "date": invoice_date, "currency_id": currency.id,
            "invoice_line_ids": [Command.create({"name": "Foreign service", "quantity": 1,
                    "price_unit": 100, "account_id": income.id, "tax_ids": [Command.clear()]})],
        })
        invoice.action_post()
        row = self.service._approve_and_record(row["id"], 1, company.id, True, method_line_id=line.id)
        payment = self.env["account.payment"].browse(row["payment_id"])
        self.assertEqual(payment.currency_id, currency)
        self.assertEqual(payment.move_id.state, "posted")
        self.assertNotEqual(abs(payment.move_id.line_ids.filtered(
            lambda l: l.account_id.account_type == "asset_receivable").balance),
            abs(invoice.line_ids.filtered(lambda l: l.account_id.account_type == "asset_receivable").balance))
        plan = self.service._settlement_batch_preview(row["id"], company.id, [invoice.id])
        self.assertEqual(plan["allocated"], 100)
        self.assertEqual(plan["currency_id"], currency.id)
        result = self.service._settle_invoice(row["id"], row["revision"], company.id, invoice.id, True, "100")
        self.assertEqual(result["allocated"], 100)
        self.assertEqual(invoice.amount_residual, 0)
        self.assertEqual(self.client._settlement_history(row["id"])["available"], 0)
        counterpart = payment.move_id.line_ids.filtered(lambda l: l.account_id.account_type == "asset_receivable")
        partials = counterpart.matched_debit_ids | counterpart.matched_credit_ids
        self.assertTrue(partials.exchange_move_id)
        self.assertTrue(all(m.state == "posted" for m in partials.exchange_move_id))

    def test_foreign_payment_requires_historical_rate(self):
        company = self.company
        currency = self.env["res.currency"].create({"name": "XQW", "symbol": "QW", "rounding": 0.01})
        company.matjari_voucher_posting_enabled = True
        company.matjari_voucher_foreign_currency_enabled = True
        line = self._cash_method()
        line.journal_id.currency_id = currency
        row = self.client._submit(self.aid, "voucher-no-fx-rate-0001", **dict(self.values, currency_id=currency.id))
        with self.assertRaises(ValidationError):
            self.service._approve_and_record(row["id"], 1, company.id, True, method_line_id=line.id)
        self.assertEqual(self.client._detail(row["id"])["state"], "pending")

    def test_cross_currency_preview_and_confirmation(self):
        company = self.company
        currency = self.env["res.currency"].create({"name": "XQX", "symbol": "QX", "rounding": 0.01})
        today = fields.Date.today()
        self.env["res.currency.rate"].create({"currency_id": currency.id,
            "company_id": company.root_id.id, "name": today - timedelta(days=2), "rate": 0.5})
        line = self._cash_method()
        company.matjari_voucher_posting_enabled = True
        company.matjari_voucher_foreign_currency_enabled = True
        revenue = self.env["account.account"].with_company(company).create({
            "name": "Cross currency revenue", "code": "VXREV", "account_type": "income",
            "company_ids": [Command.set([company.id])]})
        journal = self.env["account.journal"].with_company(company).create({
            "name": "Cross currency sales", "code": "VXS", "type": "sale",
            "company_id": company.id, "default_account_id": revenue.id})
        invoice = self.env["account.move"].with_company(company).create({
            "move_type": "out_invoice", "partner_id": self.customer.partner_id.id,
            "company_id": company.id, "journal_id": journal.id, "invoice_date": today,
            "currency_id": currency.id,
            "invoice_line_ids": [Command.create({"name": "Service", "quantity": 1,
                 "price_unit": 100, "account_id": revenue.id, "tax_ids": [Command.clear()]})]})
        invoice.action_post()
        row = self._submit()
        row = self.service._approve_and_record(row["id"], 1, company.id, True, method_line_id=line.id)
        plan = next(r for r in self.service._cross_options(row["id"], company.id)["rows"]
                    if r["invoice_id"] == invoice.id)
        self.assertEqual(plan["payment_currency_id"], company.currency_id.id)
        self.assertEqual(plan["invoice_currency_id"], currency.id)
        self.assertGreater(float(plan["invoice_amount"]), 0)
        self.assertEqual(invoice.amount_residual, 100)
        with self.assertRaises(AccessError):
            self.client._cross_options(row["id"], None)
        with self.assertRaises(ValidationError):
            self.service._cross_confirm(row["id"], row["revision"], company.id, invoice.id, "wrong", True)
        self.assertEqual(invoice.amount_residual, 100)
        result = self.service._cross_confirm(row["id"], row["revision"], company.id, invoice.id, plan["token"], True)
        self.assertEqual(result["allocation"]["token"], plan["token"])
        self.assertEqual(invoice.amount_residual, float(plan["invoice_after"]))
        history = self.client._settlement_history(row["id"])
        item = next(r for r in history["rows"] if r["invoice_id"] == invoice.id)
        self.assertEqual(item["amount"], float(plan["payment_amount"]))
        self.assertEqual(item["invoice_amount"], float(plan["invoice_amount"]))
        self.assertEqual(item["invoice_currency_id"], currency.id)
        with self.assertRaises(ValidationError):
            self.service._cross_confirm(row["id"], row["revision"], company.id, invoice.id, plan["token"], True)

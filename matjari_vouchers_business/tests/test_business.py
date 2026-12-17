import base64
import io
from unittest.mock import patch

from PIL import Image

from odoo import Command, fields, SUPERUSER_ID
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install", "matjari_vouchers_business")
class TestBusinessVouchers(TransactionCase):
    def setUp(self):
        super().setUp()
        self.a = self.env.company
        self.b = self.env["res.company"].create({"name": "Voucher business B", "currency_id": self.a.currency_id.id})
        self.c = self.env["res.company"].create({"name": "Voucher business C", "currency_id": self.a.currency_id.id})
        self.a.partner_id.write({"is_company": True, "company_id": False})
        self.b.partner_id.write({"is_company": True, "company_id": False})
        self.c.partner_id.write({"is_company": True, "company_id": False})
        self.a.matjari_business_voucher_company_ids = [Command.set([self.b.id])]
        self.b.matjari_business_voucher_company_ids = [Command.set([self.a.id])]
        self.a.matjari_voucher_posting_enabled = True
        self.b.matjari_voucher_posting_enabled = True
        group = self.env.ref("account.group_account_manager")
        internal = self.env.ref("base.group_user")
        self.users = {}
        for company in (self.a, self.b, self.c):
            user = self.env["res.users"].create({
                "name": "Voucher accountant %s" % company.id,
                "login": "business-voucher-test-%s" % company.id,
                "company_id": company.id, "company_ids": [Command.set([company.id])],
                "group_ids": [Command.set([group.id, internal.id])],
            })
            company.matjari_account_manager_ids = [Command.link(user.id)]
            self.users[company.id] = user
        self.service = self.env["matjari.business.voucher"]

    def actor(self, company):
        return self.service.with_user(self.users[company.id]).with_context({}, allowed_company_ids=[company.id])

    def submit(self, key="business-voucher-test-0001", direction="pay", other=None):
        return self.actor(self.a)._submit(self.a.id, (other or self.b).id, direction, key,
            self.a.currency_id.id, "100", fields.Date.to_string(fields.Date.today()), "cash")

    def cash_method(self, company, other, inbound):
        accounts = self.env["account.account"].with_context({}, allowed_company_ids=[company.id]).with_company(company)
        code = str(company.id)
        partner_account = accounts.create({
            "name": "Business voucher receivable" if inbound else "Business voucher payable",
            "code": "BVR" + code if inbound else "BVP" + code,
            "account_type": "asset_receivable" if inbound else "liability_payable", "reconcile": True,
            "company_ids": [Command.set([company.id])],
        })
        cash = accounts.create({"name": "Business voucher cash", "code": "BVC" + code,
                                "account_type": "asset_cash", "company_ids": [Command.set([company.id])]})
        partner = other.partner_id.with_company(company)
        if inbound:
            partner.property_account_receivable_id = partner_account
        else:
            partner.property_account_payable_id = partner_account
        journal = self.env["account.journal"].with_context({}, allowed_company_ids=[company.id]).with_company(company).create({
            "name": "Business voucher cash", "code": "BVC", "type": "cash",
            "company_id": company.id, "default_account_id": cash.id})
        methods = journal.inbound_payment_method_line_ids if inbound else journal.outbound_payment_method_line_ids
        method = methods.filtered(lambda m: m.code == "manual")
        self.assertEqual(len(method), 1)
        method.payment_account_id = cash
        return method

    def test_mutual_permission_scope_and_pending_decisions(self):
        self.assertEqual(self.actor(self.a)._counterparties(self.a.id)[0]["id"], self.b.id)
        with self.assertRaises(AccessError):
            self.submit(other=self.c)
        row = self.submit()
        self.assertEqual(row["id"], self.submit()["id"])
        with self.assertRaises(AccessError):
            self.actor(self.c)._detail(self.c.id, row["id"])
        with self.assertRaises(AccessError):
            self.actor(self.a)._detail(self.b.id, row["id"])
        with self.assertRaises(ValidationError):
            self.actor(self.a)._approve_and_record(self.a.id, row["id"], 1, True, method_line_id=1)
        with self.assertRaises(AccessError):
            self.actor(self.a)._decide_without_payment(self.a.id, row["id"], 1, "reject", "No")
        result = self.actor(self.b)._decide_without_payment(self.b.id, row["id"], 1, "reject", "Not received")
        self.assertEqual(result["state"], "rejected")
        self.assertFalse(result["own_payment_id"])
        with self.assertRaises(AccessError):
            self.actor(self.a).browse(row["id"]).read(["amount"])

    def test_native_two_company_approval(self):
        out = self.cash_method(self.a, self.b, False)
        inc = self.cash_method(self.b, self.a, True)
        row = self.submit()
        rid = row["id"]
        with self.assertRaises(ValidationError):
            self.actor(self.b)._approve_and_record(self.b.id, rid, 1, True, method_line_id=out.id)
        self.assertEqual(self.actor(self.b)._detail(self.b.id, rid)["state"], "pending")
        received = self.actor(self.b)._approve_and_record(self.b.id, rid, 1, True, method_line_id=inc.id)
        retry = self.actor(self.b)._approve_and_record(self.b.id, rid, 1, True, method_line_id=inc.id)
        self.assertEqual(retry["own_payment_id"], received["own_payment_id"])
        self.assertEqual(retry["revision"], received["revision"])
        self.assertEqual(received["state"], "recipient_recorded")
        self.assertEqual(received["own_payment_status"], "linked")
        self.assertEqual(received["other_payment_status"], "unlinked")
        pending = self.actor(self.a)._detail(self.a.id, rid)
        self.assertFalse(pending["own_payment_id"])
        self.assertNotIn("other_payment_id", pending)
        incoming = self.env["account.payment"].sudo().browse(received["own_payment_id"])
        self.assertEqual(incoming.company_id, self.b)
        self.assertEqual(incoming.partner_id, self.a.partner_id)
        self.assertEqual(incoming.payment_type, "inbound")
        self.assertEqual(incoming.partner_type, "customer")
        self.assertEqual(incoming.move_id.state, "posted")
        with self.assertRaises(ValidationError):
            self.actor(self.b)._approve_and_record(self.b.id, rid, 2, True, method_line_id=inc.id)
        with self.assertRaises(ValidationError):
            self.actor(self.a)._decide_without_payment(self.a.id, rid, 2, "withdraw")
        final = self.actor(self.a)._approve_and_record(self.a.id, rid, 2, True, method_line_id=out.id)
        self.assertEqual(final["state"], "accepted")
        self.assertEqual(final["accounting_status"], "both_recorded")
        outgoing = self.env["account.payment"].sudo().browse(final["own_payment_id"])
        self.assertEqual(outgoing.company_id, self.a)
        self.assertEqual(outgoing.partner_id, self.b.partner_id)
        self.assertEqual(outgoing.payment_type, "outbound")
        self.assertEqual(outgoing.partner_type, "supplier")
        self.assertEqual(outgoing.move_id.state, "posted")
        self.assertNotEqual(outgoing.id, incoming.id)
        second = self.submit("business-voucher-test-0002")
        opts = self.actor(self.b)._options(self.b.id, second["id"])
        self.assertTrue(any(x["id"] == incoming.id and x["already_linked"] for x in opts["candidates"]["rows"]))
        with self.assertRaises(ValidationError):
            self.actor(self.b)._approve_and_record(self.b.id, second["id"], 1, True, payment_id=incoming.id)
        with self.assertRaises(ValidationError):
            self.actor(self.b)._approve_and_record(self.b.id, second["id"], 1, True, method_line_id=inc.id)

    def _record_both(self):
        out = self.cash_method(self.a, self.b, False)
        inc = self.cash_method(self.b, self.a, True)
        row = self.submit()
        first = self.actor(self.b)._approve_and_record(self.b.id, row["id"], 1, True, method_line_id=inc.id)
        final = self.actor(self.a)._approve_and_record(self.a.id, row["id"], 2, True, method_line_id=out.id)
        return final, self.env["account.payment"].sudo().browse(final["own_payment_id"]), self.env["account.payment"].sudo().browse(first["own_payment_id"])

    def test_counter_changes_reviewing_company(self):
        row = self.submit()
        rid = row["id"]
        row = self.actor(self.b)._counter(self.b.id, rid, 1, "80", row["payment_date"], "cash", reason="Corrected amount")
        self.assertEqual(row["proposer_id"], self.b.id)
        self.assertEqual(row["amount"], 80)
        self.assertEqual(row["revision"], 2)
        self.assertEqual(self.actor(self.a)._history(self.a.id, rid)["rows"][1]["snapshot"]["amount"], 100)
        with self.assertRaises(AccessError):
            self.actor(self.b)._counter(self.b.id, rid, 2, "70", row["payment_date"], "cash", reason="Again")
        with self.assertRaises(ValidationError):
            self.actor(self.b)._approve_and_record(self.b.id, rid, 2, True, method_line_id=1)
        out = self.cash_method(self.a, self.b, False)
        inc = self.cash_method(self.b, self.a, True)
        row = self.actor(self.a)._approve_and_record(self.a.id, rid, 2, True, method_line_id=out.id)
        self.assertEqual(row["state"], "recipient_recorded")
        row = self.actor(self.b)._approve_and_record(self.b.id, rid, 3, True, method_line_id=inc.id)
        self.assertEqual(row["state"], "accepted")

    def test_bilateral_native_cancel(self):
        row, outgoing, incoming = self._record_both()
        rid = row["id"]
        row = self.actor(self.a)._cancel_request(self.a.id, rid, 3, "Wrong amount")
        with self.assertRaises(AccessError):
            self.actor(self.a)._cancel_decide(self.a.id, rid, 4, True)
        row = self.actor(self.b)._cancel_decide(self.b.id, rid, 4, True)
        self.assertEqual(row["cancellation_state"], "agreed")
        self.assertEqual(incoming.move_id.state, "posted")
        with self.assertRaises(ValidationError):
            self.actor(self.b)._cancel_resolve(self.b.id, rid, 5, "Not yet cancelled")
        with self.assertRaises(ValidationError):
            self.actor(self.a)._settlement_options(self.a.id, rid)
        incoming.with_company(self.b).action_cancel()
        row = self.actor(self.b)._cancel_resolve(self.b.id, rid, 5, "Native cancellation")
        self.assertEqual(row["own_resolution"], "cancelled")
        self.assertEqual(row["cancellation_state"], "agreed")
        self.assertEqual(outgoing.move_id.state, "posted")
        outgoing.with_company(self.a).action_cancel()
        row = self.actor(self.a)._cancel_resolve(self.a.id, rid, 6, "Native cancellation")
        self.assertEqual(row["state"], "cancelled")
        self.assertEqual(row["accounting_status"], "cancelled")
        self.assertEqual(row["own_payment_id"], outgoing.id)

    def _invoice(self, company, other, inbound, price=150):
        env = self.env["account.move"].with_context({}, allowed_company_ids=[company.id]).with_company(company).env
        account = env["account.account"].search([("code", "=", "BVREV" if inbound else "BVEXP"), ("company_ids", "in", company.id)], limit=1) or env["account.account"].create({
            "name": "Business voucher invoice", "code": "BVREV" if inbound else "BVEXP",
            "account_type": "income" if inbound else "expense",
            "company_ids": [Command.set([company.id])],
        })
        journal = env["account.journal"].search([("company_id", "=", company.id), ("code", "=", "BVI")], limit=1) or env["account.journal"].create({
            "name": "Business voucher invoices", "code": "BVI", "type": "sale" if inbound else "purchase",
            "company_id": company.id, "default_account_id": account.id,
        })
        invoice = env["account.move"].create({
            "move_type": "out_invoice" if inbound else "in_invoice",
            "partner_id": other.partner_id.id, "company_id": company.id,
            "journal_id": journal.id, "invoice_date": fields.Date.today(),
            "currency_id": company.currency_id.id,
            "invoice_line_ids": [Command.create({"name": "Test", "quantity": 1,
                "price_unit": price, "account_id": account.id, "tax_ids": [Command.clear()]})],
        })
        invoice.action_post()
        return invoice

    def test_native_invoice_and_bill_settlement(self):
        row, outgoing, incoming = self._record_both()
        rid = row["id"]
        bill = self._invoice(self.a, self.b, False)
        invoice = self._invoice(self.b, self.a, True)
        opts = self.actor(self.a)._settlement_options(self.a.id, rid)
        self.assertEqual(opts["available"], 100)
        self.assertIn(bill.id, [r["invoice_id"] for r in opts["rows"]])
        with self.assertRaises(AccessError):
            self.actor(self.a)._settle_invoice(self.a.id, rid, 3, invoice.id, True, "100")
        with self.assertRaises(ValidationError):
            self.actor(self.a)._settle_invoice(self.a.id, rid, 3, bill.id, True, "99")
        result = self.actor(self.a)._settle_invoice(self.a.id, rid, 3, bill.id, True, "100")
        self.assertEqual(result["allocated"], 100)
        self.assertEqual(bill.amount_residual, 50)
        self.assertEqual(invoice.amount_residual, 150)
        result = self.actor(self.b)._settle_invoice(self.b.id, rid, 4, invoice.id, True, "100")
        self.assertEqual(result["allocated"], 100)
        self.assertEqual(invoice.amount_residual, 50)
        own = self.actor(self.a)._settlement_history(self.a.id, rid)
        self.assertEqual([r["invoice_id"] for r in own["rows"]], [bill.id])
        self.assertEqual(own["available"], 0)
        own = self.actor(self.b)._settlement_history(self.b.id, rid)
        self.assertEqual([r["invoice_id"] for r in own["rows"]], [invoice.id])
        self.assertEqual(own["available"], 0)

    def test_private_proof_and_revision(self):
        row = self.submit()
        rid = row["id"]
        buffer = io.BytesIO()
        Image.new("RGB", (3, 3), "white").save(buffer, format="PNG")
        data = base64.b64encode(buffer.getvalue()).decode("ascii")
        with self.assertRaises(AccessError):
            self.actor(self.b)._attach_proof(self.b.id, rid, 1, data)
        with self.assertRaises(ValidationError):
            self.actor(self.a)._attach_proof(self.a.id, rid, 1, "bad-base64!")
        added = self.actor(self.a)._attach_proof(self.a.id, rid, 1, data)
        self.assertEqual(added["voucher"]["revision"], 2)
        pid = added["proof"]["id"]
        self.assertEqual(self.actor(self.b)._proof_content(self.b.id, rid, pid)["data"], data)
        with self.assertRaises(AccessError):
            self.actor(self.c)._proof_content(self.c.id, rid, pid)
        with self.assertRaises(AccessError):
            self.env["matjari.business.voucher.proof"].with_user(self.users[self.b.id]).browse(pid).read(["data"])
        with self.assertRaises(ValidationError):
            self.actor(self.a)._attach_proof(self.a.id, rid, 2, data)
        with self.assertRaises(ValidationError):
            self.actor(self.b)._counter(self.b.id, rid, 1, "90", row["payment_date"], "cash", reason="Changed")
        updated = self.actor(self.b)._counter(self.b.id, rid, 2, "90", row["payment_date"], "cash", reason="Changed")
        self.assertEqual(updated["revision"], 3)
        self.assertEqual(self.actor(self.b)._proofs(self.b.id, rid)["rows"][0]["revision"], 2)

    def test_business_report_scope(self):
        row = self.submit()
        day = row["payment_date"]
        own = self.actor(self.a)._activity_report(self.a.id, day, day)
        self.assertFalse(own["accounting_totals"])
        self.assertEqual(own["rows"][0]["direction"], "pay")
        self.assertEqual(own["rows"][0]["requested_amount"], 100)
        other = self.actor(self.b)._activity_report(self.b.id, day, day, self.a.id)
        self.assertEqual(other["rows"][0]["direction"], "receive")
        self.assertFalse(self.actor(self.c)._activity_report(self.c.id, day, day)["rows"])
        self.assertFalse(self.actor(self.a)._activity_report(self.a.id, day, day, self.c.id)["rows"])
        with self.assertRaises(AccessError):
            self.actor(self.c)._activity_report(self.a.id, day, day)
        with self.assertRaises(ValidationError):
            self.actor(self.a)._activity_report(self.a.id, "2020-01-01", day)

    def test_batch_preview_confirmation_and_rollback(self):
        row, outgoing, incoming = self._record_both()
        rid = row["id"]
        first = self._invoice(self.a, self.b, False, price=40)
        second = self._invoice(self.a, self.b, False, price=90)
        foreign = self._invoice(self.b, self.a, True, price=30)
        actor = self.actor(self.a)
        with self.assertRaises(AccessError):
            actor._settlement_batch_preview(self.a.id, rid, [first.id, foreign.id])
        with self.assertRaises(ValidationError):
            actor._settlement_batch_preview(self.a.id, rid, [first.id, first.id])
        plan = actor._settlement_batch_preview(self.a.id, rid, [first.id, second.id])
        self.assertEqual([r["amount"] for r in plan["rows"]], [40, 60])
        self.assertEqual(plan["remaining"], 0)
        allocations = [{"invoice_id": r["invoice_id"], "amount": r["amount_text"]} for r in plan["rows"]]
        wrong = [dict(r) for r in allocations]
        wrong[1]["amount"] = "59"
        with self.assertRaises(ValidationError):
            actor._settlement_batch_confirm(self.a.id, rid, 3, wrong, True)
        self.assertEqual(first.amount_residual, 40)
        self.assertEqual(second.amount_residual, 90)
        service_type = type(self.env["matjari.voucher.request"])
        original = service_type._native_settle
        def fail_second(service, voucher, line, invoice_id, expected_amount):
            if invoice_id == second.id:
                raise ValidationError("Simulated later reconciliation failure")
            return original(service, voucher, line, invoice_id, expected_amount)
        with patch.object(service_type, "_native_settle", fail_second):
            with self.assertRaises(ValidationError):
                actor._settlement_batch_confirm(self.a.id, rid, 3, allocations, True)
        (first | second).invalidate_recordset()
        self.assertEqual(first.amount_residual, 40)
        self.assertEqual(second.amount_residual, 90)
        self.assertEqual(actor._detail(self.a.id, rid)["revision"], 3)
        result = actor._settlement_batch_confirm(self.a.id, rid, 3, allocations, True)
        self.assertEqual(result["voucher"]["revision"], 4)
        self.assertEqual(first.amount_residual, 0)
        self.assertEqual(second.amount_residual, 30)
        self.assertEqual(foreign.amount_residual, 30)
        with self.assertRaises(ValidationError):
            actor._settlement_batch_confirm(self.a.id, rid, 3, allocations, True)

    def test_reminder_targets_and_revocation(self):
        self.a.matjari_notify_accounts = False
        self.b.matjari_notify_accounts = False
        self.b.matjari_voucher_reminders_enabled = True
        row = self.submit()
        voucher = self.service.sudo().browse(row["id"])
        self.assertEqual(voucher._reminder_targets(), self.b)
        self.b.matjari_notify_accounts = True
        self.assertEqual(voucher._reminder_recipients().ids, [self.users[self.b.id].id])
        self.b.matjari_business_voucher_company_ids = [Command.clear()]
        self.assertFalse(voucher._reminder_recipients())
        self.b.matjari_business_voucher_company_ids = [Command.set([self.a.id])]
        voucher.reminder_due_at = fields.Datetime.to_datetime("2000-01-01 00:00:00")
        with patch.object(type(self.env["mail.thread"]), "message_notify", autospec=True) as notify:
            self.service.with_user(SUPERUSER_ID)._cron_voucher_reminders()
            self.service.with_user(SUPERUSER_ID)._cron_voucher_reminders()
            notify.assert_called_once()
            self.assertEqual(notify.call_args.kwargs["partner_ids"], self.users[self.b.id].partner_id.ids)
        self.assertFalse(voucher.reminder_due_at)
        self.assertEqual(voucher.revision, 1)

    def test_shared_foreign_currency_requires_both_companies(self):
        currency = self.env["res.currency"].create({"name": "XQZ", "symbol": "QZ", "rounding": 0.01})
        day = fields.Date.to_string(fields.Date.today())
        args = (self.a.id, self.b.id, "pay", "business-fx-test-0001", currency.id, "100", day, "cash")
        actor = self.actor(self.a)
        with self.assertRaises(ValidationError):
            actor._submit(*args)
        self.a.matjari_voucher_foreign_currency_enabled = True
        with self.assertRaises(ValidationError):
            actor._submit(*args)
        self.b.matjari_voucher_foreign_currency_enabled = True
        row = actor._submit(*args)
        self.assertEqual(row["currency_id"], currency.id)
        self.assertEqual(row["state"], "pending")
        self.a.matjari_voucher_foreign_currency_enabled = False
        with self.assertRaises(ValidationError):
            self.actor(self.b)._options(self.b.id, row["id"])

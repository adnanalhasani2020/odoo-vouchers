from odoo import Command, fields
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

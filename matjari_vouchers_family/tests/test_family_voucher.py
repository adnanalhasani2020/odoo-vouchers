from datetime import timedelta

from odoo import Command, fields
from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install", "matjari_vouchers_family")
class TestFamilyVoucher(TransactionCase):
    def _family_context(self):
        company = self.env.company
        users = self.env["res.users"]
        portal = self.env.ref("base.group_portal")
        owner = users.create({"name": "Voucher family owner", "login": "voucher-family-owner",
                              "group_ids": [Command.set([portal.id])]})
        member = users.create({"name": "Voucher family member", "login": "voucher-family-member",
                               "group_ids": [Command.set([portal.id])]})
        identity = self.env["matjari.phone.identity"].sudo()
        identity._bind(owner, "+967700009841", "sms")
        identity._bind(member, "+967700009842", "sms")
        families = self.env["matjari.family"]
        fid = families.with_user(owner)._create_family("Voucher family")
        mid = families.with_user(owner)._invite(fid, "+967700009842")
        families.with_user(member)._respond(mid, True)
        accounts = self.env["matjari.merchant.account"]
        accounts._set_directory(company.id, True)
        aid = accounts.with_user(owner)._request(company.id)["id"]
        accounts._act(aid, "accept", company.id, 1)
        service = self.env["matjari.voucher.request"]
        row = service.with_user(owner)._submit(aid, "family-voucher-test-0001",
            "receipt", company.currency_id.id, "100", fields.Date.to_string(fields.Date.today()), "cash")
        return company, owner, member, fid, mid, aid, service, row

    def test_owner_only_and_unlinked_request(self):
        company, owner, member, fid, mid, aid, service, row = self._family_context()
        families = self.env["matjari.family"]
        result = service.with_user(owner)._family_allocations(row["id"], fid)
        self.assertEqual(result["rows"], [])
        self.assertEqual(result["status"], "unlinked")
        with self.assertRaises(AccessError):
            service.with_user(member)._family_allocations(row["id"], fid)
        other = families.with_user(member)._create_family("Other family")
        with self.assertRaises(AccessError):
            service.with_user(member)._family_allocations(row["id"], other)

    def test_native_family_invoice_allocation_does_not_restore_budget(self):
        company, owner, member, fid, mid, aid, service, row = self._family_context()
        accounts = self.env["account.account"].with_company(company)
        receivable = accounts.create({
            "name": "Family voucher receivable", "code": "FVREC",
            "account_type": "asset_receivable", "reconcile": True,
            "company_ids": [Command.set([company.id])],
        })
        income = accounts.create({
            "name": "Family voucher income", "code": "FVINC", "account_type": "income",
            "company_ids": [Command.set([company.id])],
        })
        cash = accounts.create({
            "name": "Family voucher cash", "code": "FVCASH", "account_type": "asset_cash",
            "company_ids": [Command.set([company.id])],
        })
        owner.partner_id.with_company(company).property_account_receivable_id = receivable
        journals = self.env["account.journal"].with_company(company)
        journals.create({"name": "Family voucher sales", "code": "FVS", "type": "sale",
                         "company_id": company.id, "default_account_id": income.id})
        journal = journals.create({"name": "Family voucher cash", "code": "FVC", "type": "cash",
                                   "company_id": company.id, "default_account_id": cash.id})
        method = journal.inbound_payment_method_line_ids.filtered(lambda l: l.code == "manual")
        self.assertEqual(len(method), 1)
        method.payment_account_id = cash
        scope = self.env["matjari.family.merchant.scope"].create({
            "company_id": company.id, "sponsor_id": owner.id, "approved": True,
        })
        product = self.env["product.product"].with_company(company).create({
            "name": "Family voucher service", "type": "service", "list_price": 20,
            "invoice_policy": "order", "property_account_income_id": income.id,
            "taxes_id": [Command.clear()],
        })
        now = fields.Datetime.now()
        gid = self.env["matjari.family.grant"].with_user(owner)._configure(
            mid, scope.id, str(now - timedelta(hours=1)), str(now + timedelta(days=1)),
            1000, "allow", product.ids)
        quote = self.env["sale.order"].with_user(member)._family_quote(
            gid, "family-voucher-sale-0001", [{"product_id": product.id, "quantity": 1}])
        order = self.env["sale.order"].browse(quote["id"])
        order.action_confirm()
        invoice = order._create_invoices()
        self.assertEqual(len(invoice), 1)
        invoice.action_post()
        self.assertEqual(invoice.partner_id, owner.partner_id)
        self.assertEqual(invoice.amount_residual, 20)
        grant = order.family_grant_id
        spent = grant._used()
        self.assertEqual(spent, 20)
        company.matjari_voucher_posting_enabled = True
        row = service._approve_and_record(row["id"], 1, company.id, True, method_line_id=method.id)
        result = service._settle_invoice(row["id"], row["revision"], company.id,
                                         invoice.id, True, "20")
        self.assertEqual(result["allocated"], 20)
        self.assertEqual(invoice.amount_residual, 0)
        allocations = service.with_user(owner)._family_allocations(row["id"], fid)
        self.assertEqual(len(allocations["rows"]), 1)
        self.assertEqual(allocations["rows"][0]["invoice_id"], invoice.id)
        self.assertEqual(allocations["rows"][0]["amount"], 20)
        self.assertEqual(allocations["rows"][0]["orders"][0]["id"], order.id)
        self.assertEqual(grant._used(), spent)
        with self.assertRaises(AccessError):
            service.with_user(member)._family_allocations(row["id"], fid)
        other_fid = self.env["matjari.family"].with_user(owner)._create_family("Other owner family")
        other_result = service.with_user(owner)._family_allocations(row["id"], other_fid)
        self.assertEqual(other_result["rows"], [])
        self.assertTrue(other_result["other_allocations_excluded"])

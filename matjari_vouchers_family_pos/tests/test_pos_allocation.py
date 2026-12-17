from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError
from odoo.tests import tagged
from odoo.addons.point_of_sale.tests.common import CommonPosTest


@tagged("post_install", "-at_install", "matjari_vouchers_family_pos")
class TestFamilyPOSVoucher(CommonPosTest):
    def test_native_pos_receivable_settlement(self):
        users = self.env["res.users"]
        owner = users.create({"name": "Voucher POS owner", "login": "voucher-pos-owner"})
        buyer = users.create({"name": "Voucher POS buyer", "login": "voucher-pos-buyer"})
        identity = self.env["matjari.phone.identity"].sudo()
        identity._bind(owner, "+967700009861", "sms")
        identity._bind(buyer, "+967700009862", "sms")
        config = self.pos_config_usd
        company = config.company_id
        config.write({"payment_method_ids": [(6, 0, self.credit_payment_method.ids)]})
        config.open_ui()
        config.current_session_id.set_opening_control(0, "")
        product = self.env["product.product"].create({
            "name": "Voucher POS service", "type": "service", "available_in_pos": True,
            "list_price": 20, "taxes_id": [(5, 0, 0)]})
        families = self.env["matjari.family"]
        fid = families.with_user(owner)._create_family("Voucher POS family")
        mid = families.with_user(owner)._invite(fid, "+967700009862")
        families.with_user(buyer)._respond(mid, True)
        scope = self.env["matjari.family.merchant.scope"].sudo().with_company(company).create({
            "company_id": company.id, "sponsor_id": owner.id, "approved": True})
        now = fields.Datetime.now()
        gid = self.env["matjari.family.grant"].with_user(owner)._configure(
            mid, scope.id, str(now - timedelta(hours=1)), str(now + timedelta(days=1)),
            100, "allow", product.ids)
        grant = self.env["matjari.family.grant"].sudo().browse(gid)
        order, _refund = self.create_backend_pos_order({
            "pos_config": config, "order_data": {"partner_id": owner.partner_id.id},
            "line_data": [{"product_id": product.id, "qty": 2}]})
        info = order.action_family_pos_prepare(gid)
        member = self.env["pos.order"].with_user(buyer)
        preview = member._family_pos_consent(order.id, info["code"])
        member._family_pos_consent(order.id, info["code"], preview["digest"])
        order.action_family_pos_finalize()
        invoice = order.account_move
        self.assertEqual(invoice.state, "posted")
        self.assertEqual(invoice.amount_residual, 40)
        self.assertEqual(order.payment_ids.payment_method_id.type, "pay_later")
        self.assertEqual(grant._used(), 40)
        accounts = self.env["matjari.merchant.account"].with_company(company)
        accounts._set_directory(company.id, True)
        aid = accounts.with_user(owner)._request(company.id)["id"]
        accounts._act(aid, "accept", company.id, 1)
        service = self.env["matjari.voucher.request"].with_company(company)
        client = service.with_user(owner)
        row = client._submit(aid, "voucher-pos-test-0001", "receipt", company.currency_id.id,
                             "40", fields.Date.to_string(fields.Date.today()), "cash")
        self.assertEqual(client._pos_allocations(row["id"])["rows"], [])
        with self.assertRaises(AccessError):
            service.with_user(buyer)._pos_allocations(row["id"])
        native = self.env["account.account"].with_company(company)
        cash = native.create({"name": "Voucher POS cash", "code": "VPCASH",
                              "account_type": "asset_cash", "company_ids": [(6, 0, [company.id])]})
        journal = self.env["account.journal"].with_company(company).create({
            "name": "Voucher POS cash", "code": "VPC", "type": "cash",
            "company_id": company.id, "default_account_id": cash.id})
        method = journal.inbound_payment_method_line_ids.filtered(lambda l: l.code == "manual")
        method.payment_account_id = cash
        company.matjari_voucher_posting_enabled = True
        row = service._approve_and_record(row["id"], 1, company.id, True, method_line_id=method.id)
        self.assertIn(invoice.id, [r["invoice_id"] for r in service._settlement_options(row["id"], company.id)["rows"]])
        result = service._settle_invoice(row["id"], row["revision"], company.id, invoice.id, True, "40")
        self.assertEqual(result["allocated"], 40)
        self.assertEqual(invoice.amount_residual, 0)
        self.assertEqual(len(order.payment_ids), 1)
        self.assertEqual(grant._used(), 40)
        rows = client._pos_allocations(row["id"])["rows"]
        self.assertEqual(rows[0]["pos_order_id"], order.id)
        family = client._family_allocations(row["id"], fid)
        self.assertEqual(family["rows"][0]["source"], "pos")
        self.assertEqual(family["rows"][0]["orders"][0]["id"], order.id)
        with self.assertRaises(AccessError):
            service.with_user(buyer)._family_allocations(row["id"], fid)

from odoo import Command, fields
from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install", "matjari_vouchers_family")
class TestFamilyVoucher(TransactionCase):
    def test_owner_only_and_unlinked_request(self):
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
        result = service.with_user(owner)._family_allocations(row["id"], fid)
        self.assertEqual(result["rows"], [])
        self.assertEqual(result["status"], "unlinked")
        with self.assertRaises(AccessError):
            service.with_user(member)._family_allocations(row["id"], fid)
        other = families.with_user(member)._create_family("Other family")
        with self.assertRaises(AccessError):
            service.with_user(member)._family_allocations(row["id"], other)

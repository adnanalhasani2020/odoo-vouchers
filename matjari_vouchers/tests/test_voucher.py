import base64
import io

from PIL import Image

from odoo import Command, fields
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

    def test_idempotency_and_no_automatic_posting(self):
        payments = self.env["account.payment"].sudo().search_count([])
        moves = self.env["account.move"].sudo().search_count([])
        first = self._submit()
        self.assertEqual(first["id"], self._submit()["id"])
        with self.assertRaises(ValidationError):
            self.client._submit(self.aid, "voucher-test-key-0001", **dict(self.values, amount="200"))
        with self.assertRaises(AccessError):
            self.client._decide(first["id"], 1, "accept")
        accepted = self.service._decide(first["id"], 1, "accept", self.company.id)
        self.assertEqual(accepted["state"], "accepted")
        self.assertEqual(accepted["payment_status"], "unlinked")
        self.assertEqual(payments, self.env["account.payment"].sudo().search_count([]))
        self.assertEqual(moves, self.env["account.move"].sudo().search_count([]))
        with self.assertRaises(ValidationError):
            self.service._decide(first["id"], 1, "accept", self.company.id)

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
            self.service._decide(row["id"], 1, "accept", self.company.id)
        self.assertEqual(self.client._decide(row["id"], 1, "withdraw")["state"], "withdrawn")

    def test_merchant_origin_disbursement(self):
        row = self.service._submit(self.aid, "voucher-test-merchant-1",
                                   company_id=self.company.id, **dict(self.values, kind="disbursement"))
        with self.assertRaises(AccessError):
            self.service._decide(row["id"], 1, "accept", self.company.id)
        self.assertEqual(self.client._decide(row["id"], 1, "reject", reason="Not received")["state"], "rejected")

    def test_unrelated_payment_cannot_link(self):
        row = self._submit()
        row = self.service._decide(row["id"], 1, "accept", self.company.id)
        with self.assertRaises(AccessError):
            self.client._link_payment(row["id"], 2, 2147483647, None)
        with self.assertRaises(AccessError):
            self.service._link_payment(row["id"], 2, 2147483647, self.company.id)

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
            self.service._decide(row["id"], 1, "accept", self.company.id)
        self.assertEqual(self.service._decide(row["id"], 2, "accept", self.company.id)["state"], "accepted")

    def test_cancellation_requires_other_side(self):
        row = self._submit()
        row = self.service._decide(row["id"], 1, "accept", self.company.id)
        row = self.client._cancel_request(row["id"], 2, "Wrong transfer")
        self.assertEqual(row["cancellation_state"], "pending")
        with self.assertRaises(AccessError):
            self.client._cancel_decide(row["id"], 3, True)
        with self.assertRaises(ValidationError):
            self.service._link_payment(row["id"], 3, 1, self.company.id)
        with self.assertRaises(ValidationError):
            self.service._post_payment(row["id"], 3, self.company.id, 1, True)
        row = self.service._cancel_decide(row["id"], 3, True, company_id=self.company.id)
        self.assertEqual(row["state"], "cancelled")
        self.assertEqual(row["cancellation_state"], "resolved")
        self.assertEqual(row["payment_status"], "unlinked")

    def test_posting_disabled_and_explicit_confirmation(self):
        row = self._submit()
        row = self.service._decide(row["id"], 1, "accept", self.company.id)
        self.company.matjari_voucher_posting_enabled = False
        with self.assertRaises(ValidationError):
            self.service._post_payment(row["id"], 2, self.company.id, 1, False)
        with self.assertRaises(AccessError):
            self.service._post_payment(row["id"], 2, self.company.id, 1, True)
        with self.assertRaises(AccessError):
            self.client._post_payment(row["id"], 2, self.company.id, 1, True)
        self.assertEqual(self.client._detail(row["id"])["payment_status"], "unlinked")

    def test_cancellation_reject_and_retry(self):
        row = self._submit()
        row = self.service._decide(row["id"], 1, "accept", self.company.id)
        row = self.service._cancel_request(row["id"], 2, "Mistake", self.company.id)
        with self.assertRaises(ValidationError):
            self.client._cancel_decide(row["id"], 3, False)
        row = self.client._cancel_decide(row["id"], 3, False, "Verified")
        self.assertEqual(row["cancellation_state"], "rejected")
        row = self.client._cancel_request(row["id"], 4, "New information")
        self.assertEqual(row["cancellation_state"], "pending")

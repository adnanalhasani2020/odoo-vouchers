from odoo import api, fields, models

from odoo.addons.matjari_vouchers.models.reminders import (
    REMINDER_DELAY, merchant_reminder_users, queue_due_reminders,
)


class BusinessVoucherReminders(models.Model):
    _inherit = "matjari.business.voucher"

    reminder_due_at = fields.Datetime(index=True, copy=False)

    def _reminder_targets(self):
        self.ensure_one()
        parties = self.payer_id | self.payee_id
        if self.cancellation_state == "pending":
            return parties - self.cancellation_company_id
        if self.cancellation_state == "agreed" and self.state != "cancelled":
            return self.side_ids.filtered(lambda s: s.payment_id and s.resolution == "none").company_id
        if self.state == "pending":
            return parties - self._proposer()
        if self.state == "recipient_recorded":
            return self._proposer()
        return parties.browse()

    def _event(self, company, actor_id, action, reason=""):
        result = super()._event(company, actor_id, action, reason)
        self.write({"reminder_due_at": fields.Datetime.now() + REMINDER_DELAY if self._reminder_targets() else False})
        return result

    def _reminder_recipients(self):
        self.ensure_one()
        users = self.env["res.users"].browse()
        payer, payee = self.payer_id, self.payee_id
        if (not payer.active or not payee.active
                or payee not in payer.matjari_business_voucher_company_ids
                or payer not in payee.matjari_business_voucher_company_ids):
            return users
        for company in self._reminder_targets():
            if self.cancellation_state == "pending":
                excluded = (self.cancellation_actor_id.id,)
            elif self.state == "pending":
                excluded = (self._proposer_actor().id,)
            elif self.state == "recipient_recorded" and self.cancellation_state != "agreed":
                other = self.side_ids.filtered(lambda s: s.company_id != company)
                excluded = tuple(other.actor_id.ids)
            else:
                excluded = ()
            users |= merchant_reminder_users(company, finance=True, excluded=excluded)
        return users

    @api.model
    def _cron_voucher_reminders(self):
        return queue_due_reminders(self)

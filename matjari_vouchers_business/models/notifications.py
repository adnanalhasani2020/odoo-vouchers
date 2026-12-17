from odoo import models, _


class BusinessNotifications(models.Model):
    _inherit = "matjari.business.voucher"

    def _event(self, company, actor_id, action, reason=""):
        result = super()._event(company, actor_id, action, reason)
        # Keep private invoice settlement entirely local, including notifications.
        if action not in ("submit", "counter", "record", "reject", "withdraw",
                          "attach_proof", "cancel_request", "cancel_accept", "cancel_reject",
                          "cancel_withdraw", "cancel_resolve"):
            return result
        other = self.payee_id if company == self.payer_id else self.payer_id
        if not other.active or not other.matjari_notify_accounts:
            return result
        recipients = other.matjari_account_manager_ids.filtered(
            lambda u: u.active and u._is_internal() and other in u.company_ids
            and u.id != actor_id and u.with_user(u).has_group("account.group_account_manager"))
        if recipients:
            self.env["mail.thread"].sudo().with_context({}, mail_notify_force_send=False).message_notify(
                partner_ids=recipients.partner_id.ids, subject=_("Business voucher update"),
                body=_("A business voucher request was updated. Open the platform to review it."))
        return result

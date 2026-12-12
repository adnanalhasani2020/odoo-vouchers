from datetime import timedelta

from odoo import api, fields, models, _
from odoo.exceptions import AccessError


REMINDER_DELAY = timedelta(hours=48)
REMINDER_LIMIT = 100


def merchant_reminder_users(company, finance=False, excluded=()):
    if not company.active or not company.matjari_notify_accounts or not company.matjari_voucher_reminders_enabled:
        return company.env["res.users"].browse()
    return company.matjari_account_manager_ids.filtered(
        lambda u: u.active and u._is_internal() and company in u.company_ids
        and u.id not in excluded
        and (u.with_user(u).has_group("account.group_account_manager")
             or (not finance and u in company.matjari_voucher_reviewer_ids)))


def queue_due_reminders(model):
    """One generic native notification per actionable request revision.
    The due marker and queued native mail share the transaction.
    """
    if not model.env.is_superuser():
        raise AccessError(_("Scheduled reminder service only."))
    now = fields.Datetime.now()
    records = model.sudo().with_context({}).search([
        ("reminder_due_at", "!=", False), ("reminder_due_at", "<=", now),
    ], order="reminder_due_at, id", limit=REMINDER_LIMIT)
    for row in records.try_lock_for_update():
        row.invalidate_recordset()
        if not row.reminder_due_at or row.reminder_due_at > now:
            continue
        users = row._reminder_recipients()
        if users:
            row.env["mail.thread"].sudo().with_context(
                {}, mail_notify_force_send=False).message_notify(
                partner_ids=users.partner_id.ids,
                subject=_("Pending voucher reminder"),
                body=_("A voucher request may need your attention. Open the platform to review pending requests."))
        # Also clear skipped records. No repeated notices and no backlog for opt-out users.
        row.write({"reminder_due_at": False})


class Company(models.Model):
    _inherit = "res.company"

    matjari_voucher_reminders_enabled = fields.Boolean(
        string="Enable voucher reminders", default=False, groups="base.group_system",
        help="Queue one generic reminder after 48 hours without a new request revision. "
             "Requires existing merchant notification opt-in.")


class VoucherReminders(models.Model):
    _inherit = "matjari.voucher.request"

    reminder_due_at = fields.Datetime(index=True, copy=False)

    def _reminder_target(self):
        self.ensure_one()
        if self.cancellation_state == "pending":
            return "merchant" if self.cancellation_side == "customer" else "customer", False
        if self.cancellation_state == "agreed" and self.state == "accepted":
            return "merchant", True
        if self.state == "pending":
            return "merchant" if self.proposer_side == "customer" else "customer", False
        if self.state == "confirmed":
            return "merchant", True
        return None, False

    def _event(self, actor_id, side, action, reason="", notify=True):
        result = super()._event(actor_id, side, action, reason, notify=notify)
        target, _finance = self._reminder_target()
        self.write({"reminder_due_at": fields.Datetime.now() + REMINDER_DELAY if target else False})
        return result

    def _reminder_recipients(self):
        self.ensure_one()
        empty = self.env["res.users"].browse()
        target, finance = self._reminder_target()
        company = self.company_id
        if not target or not company.active or not company.matjari_notify_accounts or not company.matjari_voucher_reminders_enabled:
            return empty
        try:
            self._require_active(self.account_id)
            self._require_contact(self.account_id, self.partner_snapshot_id)
        except AccessError:
            return empty
        if target == "customer":
            return self.customer_id if self.customer_id.active and not self.customer_id._is_public() else empty
        return merchant_reminder_users(company, finance, excluded=(self.customer_id.id,))

    @api.model
    def _cron_voucher_reminders(self):
        return queue_due_reminders(self)

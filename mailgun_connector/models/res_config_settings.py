# -*- coding: utf-8 -*-
from odoo import api, fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    mailgun_webhook_signing_key = fields.Char(
        string='Webhook Signing Key',
        config_parameter='mailgun.webhook_signing_key',
        help="Mailgun HTTP webhook signing key (Mailgun → Webhooks). Used to verify "
             "the HMAC signature on every incoming webhook call.")
    mailgun_api_key = fields.Char(
        string='Private API Key',
        config_parameter='mailgun.api_key',
        help="Mailgun private API key. Used only for the suppression-list backfill.")
    mailgun_domain = fields.Char(
        string='Sending Domain',
        config_parameter='mailgun.domain',
        help="The Mailgun sending domain, e.g. mg.example.com.")
    mailgun_api_base = fields.Char(
        string='API Base URL',
        config_parameter='mailgun.api_base',
        default='https://api.mailgun.net/v3',
        help="https://api.mailgun.net/v3 (US region) or "
             "https://api.eu.mailgun.net/v3 (EU region).")
    mailgun_blacklist_on_bounce = fields.Boolean(
        string='Blacklist on hard bounce',
        config_parameter='mailgun.blacklist_on_bounce', default=True)
    mailgun_blacklist_on_complaint = fields.Boolean(
        string='Blacklist on spam complaint',
        config_parameter='mailgun.blacklist_on_complaint', default=True)
    mailgun_blacklist_on_unsubscribe = fields.Boolean(
        string='Blacklist on unsubscribe',
        config_parameter='mailgun.blacklist_on_unsubscribe', default=True)
    mailgun_webhook_url = fields.Char(
        string='Webhook URL', compute='_compute_mailgun_webhook_url',
        help="Paste this URL into Mailgun → Webhooks.")

    @api.depends('company_id')
    def _compute_mailgun_webhook_url(self):
        base = (self.env['ir.config_parameter'].sudo().get_param('web.base.url') or '').rstrip('/')
        for rec in self:
            rec.mailgun_webhook_url = '%s/mailgun/webhook' % base

    def action_mailgun_sync_suppressions(self):
        self.ensure_one()
        count = self.env['mailgun.event']._sync_suppressions()
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': 'Mailgun Connector',
                'message': '%s suppression entries processed.' % count,
                'type': 'success' if count else 'warning',
                'sticky': False,
            },
        }

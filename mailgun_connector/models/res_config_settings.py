# -*- coding: utf-8 -*-
import secrets

from odoo import api, fields, models
from odoo.exceptions import UserError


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
    mailgun_connected = fields.Boolean(
        string='Webhooks Connected', config_parameter='mailgun.connected', readonly=True,
        help="On once the module has registered its webhooks in Mailgun for you.")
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

    def action_connect_mailgun(self):
        """One-click setup: with just the private API key + sending domain, register
        the webhooks in Mailgun and wire a shared secret so inbound calls verify —
        no signing key, no manual webhook pasting."""
        self.ensure_one()
        icp = self.env['ir.config_parameter'].sudo()
        if not (icp.get_param('mailgun.api_key') and icp.get_param('mailgun.domain')):
            raise UserError(
                "Enter your Mailgun Private API Key and Sending Domain above, click "
                "Save, then Connect.")
        base = (icp.get_param('web.base.url') or '').rstrip('/')
        if not base.startswith('https://'):
            raise UserError(
                "Mailgun can only reach a public HTTPS address, but this Odoo's base "
                "URL is %s. Set a public HTTPS base URL first." % (base or '(unset)'))
        secret = icp.get_param('mailgun.webhook_secret') or secrets.token_hex(16)
        icp.set_param('mailgun.webhook_secret', secret)
        callback = '%s/mailgun/webhook?t=%s' % (base, secret)
        try:
            registered, failed = self.env['mailgun.event']._register_webhooks(callback)
        except PermissionError as e:
            raise UserError(
                "Mailgun rejected your API key — double-check the Private API Key. (%s)" % e)
        except Exception as e:  # noqa: BLE001 — surface any connectivity error to the user
            raise UserError("Could not reach Mailgun: %s" % e)
        icp.set_param('mailgun.connected', registered and '1' or '')
        msg = "Connected — Mailgun will now notify Odoo. Registered: %s." % (
            ', '.join(registered) or 'none')
        if failed:
            msg += " Could not register: %s." % ', '.join(failed)
        return {
            'type': 'ir.actions.client', 'tag': 'display_notification',
            'params': {
                'title': 'Mailgun Connector',
                'message': msg,
                'type': 'success' if registered and not failed else 'warning',
                'sticky': bool(failed),
                'next': {'type': 'ir.actions.act_window_close'},
            },
        }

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

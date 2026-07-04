# -*- coding: utf-8 -*-
"""Mailgun delivery-event log + ingestion engine.

A single code path (`_process_event`) is shared by the webhook controller and the
suppression backfill. It is idempotent on `mailgun_id`, so Mailgun's at-least-once
webhook retries and repeated backfill runs never double-apply side effects.
"""
import json
import logging
from datetime import datetime

import requests
from psycopg2 import IntegrityError

from odoo import api, fields, models
from odoo.tools import email_normalize

_logger = logging.getLogger(__name__)

# Mailgun event-data.event values that mutate Odoo state. Everything else is
# logged only (delivered / opened / clicked / accepted / ...).
BOUNCE_EVENTS = {'failed'}
COMPLAINT_EVENTS = {'complained'}
UNSUB_EVENTS = {'unsubscribed'}

# Mailgun Suppressions API path -> (event_type, severity) we record it as.
SUPPRESSION_ENDPOINTS = {
    'bounces': ('failed', 'permanent'),
    'complaints': ('complained', ''),
    'unsubscribes': ('unsubscribed', ''),
}


class MailgunEvent(models.Model):
    _name = 'mailgun.event'
    _description = 'Mailgun Delivery Event'
    _order = 'event_timestamp desc, id desc'
    _rec_name = 'recipient'

    mailgun_id = fields.Char(
        string='Mailgun Event ID', required=True, index=True,
        help="Mailgun's unique event id (event-data.id), or a synthetic id for "
             "backfilled suppression entries. Enforces idempotency.")
    event_type = fields.Char(string='Event', index=True)
    severity = fields.Char(string='Severity', help="permanent / temporary, for failed events.")
    recipient = fields.Char(string='Recipient', index=True)
    message_id = fields.Char(string='Message-Id', index=True)
    event_timestamp = fields.Datetime(string='Event Time')
    reason = fields.Char(string='Reason')
    failure_code = fields.Char(string='Delivery Code')
    raw_payload = fields.Text(string='Raw Payload')
    trace_id = fields.Many2one('mailing.trace', string='Mailing Trace', ondelete='set null')
    mailing_id = fields.Many2one('mailing.mailing', string='Mailing', ondelete='set null')
    partner_id = fields.Many2one('res.partner', string='Contact', ondelete='set null')
    action_taken = fields.Selection([
        ('none', 'Logged only'),
        ('bounced', 'Marked bounced'),
        ('blacklisted', 'Blacklisted'),
        ('opt_out', 'Opted out'),
    ], default='none', index=True)

    _mailgun_id_uniq = models.Constraint(
        'unique(mailgun_id)',
        'This Mailgun event has already been recorded.',
    )

    # ------------------------------------------------------------------
    # Config helpers
    # ------------------------------------------------------------------
    @api.model
    def _get_param(self, key, default=None):
        return self.env['ir.config_parameter'].sudo().get_param('mailgun.%s' % key, default)

    @api.model
    def _toggle(self, key):
        """A boolean ir.config_parameter, defaulting to True when unset."""
        val = self._get_param(key, 'True')
        return str(val).strip().lower() not in ('0', 'false', 'no', '')

    # ------------------------------------------------------------------
    # Matching
    # ------------------------------------------------------------------
    @api.model
    def _match_trace(self, message_id, recipient):
        """Return (trace, matched_by_message_id). The bool gates per-campaign
        status writes: a recipient-only fallback match must NOT mutate a trace's
        bounce status (it could be an unrelated recent campaign)."""
        Trace = self.env['mailing.trace']
        if message_id:
            mid = message_id.strip()
            bare = mid.lstrip('<').rstrip('>')
            candidates = {mid, bare, '<%s>' % bare}
            trace = Trace.search([('message_id', 'in', list(candidates))], limit=1)
            if trace:
                return trace, True
        # Fall back to the most recent trace for this recipient only when we have
        # no Message-Id (a loose link for visibility; never authoritative).
        if recipient and not message_id:
            return Trace.search([('email', '=ilike', recipient)], order='id desc', limit=1), False
        return Trace, False

    @api.model
    def _match_partner(self, recipient):
        if not recipient:
            return self.env['res.partner']
        return self.env['res.partner'].search([('email', '=ilike', recipient)], limit=1)

    # ------------------------------------------------------------------
    # Ingestion
    # ------------------------------------------------------------------
    @api.model
    def _process_event(self, event_data):
        """Idempotently record one Mailgun event-data dict and apply deliverability
        side effects. Returns the mailgun.event record (the existing one if the
        event was already seen)."""
        if not isinstance(event_data, dict):
            return self.browse()

        mg_id = event_data.get('id') or event_data.get('mailgun_id')
        if not mg_id:
            # Synthesize a stable id so retries / backfills remain idempotent.
            parts = (event_data.get('event'), event_data.get('recipient'),
                     event_data.get('timestamp'))
            if not any(parts):
                _logger.warning('Mailgun event with no id and no identifying fields; '
                                'skipping to avoid an all-None idempotency collision.')
                return self.browse()
            mg_id = 'evt:%s:%s:%s' % parts
        existing = self.search([('mailgun_id', '=', mg_id)], limit=1)
        if existing:
            return existing

        event_type = (event_data.get('event') or '').lower()
        severity = (event_data.get('severity') or '').lower()
        recipient = (event_data.get('recipient') or '').strip().lower()
        headers = (event_data.get('message') or {}).get('headers') or {}
        message_id = headers.get('message-id') or event_data.get('message-id') or ''
        ds = event_data.get('delivery-status') or {}
        reason = event_data.get('reason') or ds.get('message') or ds.get('description') or ''
        code = ds.get('code')

        event_dt = False
        ts = event_data.get('timestamp')
        if ts:
            try:
                event_dt = fields.Datetime.to_string(datetime.utcfromtimestamp(float(ts)))
            except (TypeError, ValueError, OverflowError, OSError):
                event_dt = False

        trace, trace_exact = self._match_trace(message_id, recipient)
        partner = self._match_partner(recipient)

        vals = {
            'mailgun_id': mg_id,
            'event_type': event_type,
            'severity': severity,
            'recipient': recipient,
            'message_id': message_id,
            'event_timestamp': event_dt,
            'reason': (reason or '')[:255] or False,
            'failure_code': str(code) if code else False,
            'raw_payload': json.dumps(event_data, default=str)[:65535],
            'trace_id': trace.id if trace else False,
            'mailing_id': trace.mass_mailing_id.id if (trace and trace.mass_mailing_id) else False,
            'partner_id': partner.id if partner else False,
            'action_taken': 'none',
        }
        try:
            with self.env.cr.savepoint():
                record = self.create(vals)
                record.flush_recordset()
        except IntegrityError:
            # A concurrent webhook retry inserted the same event between our
            # search and create. Return the winner; it owns the side effects.
            existing = self.search([('mailgun_id', '=', mg_id)], limit=1)
            if existing:
                return existing
            raise
        record._apply_side_effects(trace, partner, trace_exact)
        return record

    def _maybe_blacklist(self, toggle_key):
        """Blacklist the normalized recipient if the toggle is on. Returns True if
        added. Normalizing guards mail.blacklist._add against junk addresses from
        forged-but-signed payloads or messy suppression lists."""
        email = email_normalize(self.recipient or '')
        if email and self._toggle(toggle_key):
            self.env['mail.blacklist'].sudo()._add(email)
            return True
        return False

    def _bounce_partner(self, partner):
        if partner:
            partner.sudo().message_bounce = partner.message_bounce + 1

    def _apply_side_effects(self, trace, partner, trace_exact=False):
        self.ensure_one()
        event_type = self.event_type or ''
        is_bounce = event_type in BOUNCE_EVENTS
        is_perm_bounce = is_bounce and self.severity == 'permanent'
        is_soft_bounce = is_bounce and self.severity != 'permanent'
        is_complaint = event_type in COMPLAINT_EVENTS
        is_unsub = event_type in UNSUB_EVENTS

        # Per-campaign status writes only when the trace was matched by Message-Id;
        # a recipient-only fallback could point at an unrelated recent campaign.
        write_trace = bool(trace and trace_exact)
        action = 'none'

        if is_soft_bounce:
            self._bounce_partner(partner)            # count, never blacklist
            action = 'bounced'

        elif is_perm_bounce:
            if write_trace:
                trace.sudo().write({
                    'trace_status': 'bounce',
                    'failure_type': 'mail_bounce',
                    'failure_reason': self.reason or 'Mailgun permanent failure',
                })
            self._bounce_partner(partner)
            action = 'blacklisted' if self._maybe_blacklist('blacklist_on_bounce') else 'bounced'

        elif is_complaint:
            if write_trace:
                trace.sudo().write({
                    'trace_status': 'bounce',
                    'failure_type': 'mail_optout',
                    'failure_reason': self.reason or 'Spam complaint',
                })
            action = 'blacklisted' if self._maybe_blacklist('blacklist_on_complaint') else 'opt_out'

        elif is_unsub:
            action = 'blacklisted' if self._maybe_blacklist('blacklist_on_unsubscribe') else 'opt_out'

        if action != 'none':
            self.action_taken = action
        return action

    # ------------------------------------------------------------------
    # One-click webhook registration (Mailgun Webhooks API)
    # ------------------------------------------------------------------
    # Mailgun's own webhook ids — registering these points them at our endpoint.
    _WEBHOOK_EVENTS = ('permanent_fail', 'temporary_fail', 'complained', 'unsubscribe')

    @api.model
    def _register_webhooks(self, callback_url):
        """Create-or-update the Mailgun webhooks so every deliverability event POSTs
        to ``callback_url``. Uses the private API key. Returns (registered, failed)
        lists of event ids. Raises PermissionError if Mailgun rejects the key."""
        api_key = self._get_param('api_key')
        domain = self._get_param('domain')
        base = (self._get_param('api_base') or 'https://api.mailgun.net/v3').rstrip('/')
        if not api_key or not domain:
            raise ValueError('Mailgun API key and sending domain must be set first.')
        auth = ('api', api_key)
        registered, failed = [], []
        for ev in self._WEBHOOK_EVENTS:
            try:
                # PUT updates an existing webhook; a 404 means it doesn't exist yet → POST creates it.
                resp = requests.put('%s/domains/%s/webhooks/%s' % (base, domain, ev),
                                    auth=auth, data={'url': callback_url}, timeout=30)
                if resp.status_code == 404:
                    resp = requests.post('%s/domains/%s/webhooks' % (base, domain),
                                         auth=auth, data={'id': ev, 'url': callback_url}, timeout=30)
                if resp.status_code in (401, 403):
                    raise PermissionError('Mailgun rejected the API key (HTTP %s).' % resp.status_code)
                (registered if resp.ok else failed).append(ev)
            except PermissionError:
                raise
            except requests.RequestException as e:
                _logger.warning('Mailgun webhook %s registration failed: %s', ev, e)
                failed.append(ev)
        return registered, failed

    # ------------------------------------------------------------------
    # Suppression backfill (Mailgun Suppressions API)
    # ------------------------------------------------------------------
    @api.model
    def _sync_suppressions(self):
        """Pull Mailgun's existing bounce / complaint / unsubscribe suppression
        lists and mirror them into Odoo via `_process_event`. Idempotent. No-op
        (logged) if api_key/domain are unset. Safe to run from a cron."""
        api_key = self._get_param('api_key')
        domain = self._get_param('domain')
        base = (self._get_param('api_base') or 'https://api.mailgun.net/v3').rstrip('/')
        if not api_key or not domain:
            _logger.warning('Mailgun suppression sync skipped: api_key/domain not configured.')
            return 0

        total = 0
        for path, (event_type, severity) in SUPPRESSION_ENDPOINTS.items():
            url = '%s/%s/%s' % (base, domain, path)
            params = {'limit': 1000}
            while url:
                try:
                    resp = requests.get(url, auth=('api', api_key), params=params, timeout=30)
                    resp.raise_for_status()
                    data = resp.json()
                except Exception as e:  # noqa: BLE001 — never let one list break the run
                    _logger.error('Mailgun suppression fetch failed for %s: %s', path, e)
                    break
                items = data.get('items') or []
                for it in items:
                    addr = (it.get('address') or '').strip().lower()
                    if not addr:
                        continue
                    syn_id = 'suppression:%s:%s' % (path, addr)
                    try:
                        is_new = not self.search_count([('mailgun_id', '=', syn_id)])
                        self._process_event({
                            'id': syn_id,
                            'event': event_type,
                            'severity': severity,
                            'recipient': addr,
                            'reason': it.get('error') or it.get('reason')
                            or 'Mailgun suppression list',
                        })
                        if is_new:
                            total += 1
                    except Exception as e:  # noqa: BLE001 — one bad row must not abort the sync
                        _logger.warning('Mailgun suppression row failed (%s): %s', addr, e)
                paging = data.get('paging') or {}
                nxt = paging.get('next')
                url = nxt if (nxt and items) else None
                params = {}  # the "next" URL already carries its query string
        _logger.info('Mailgun suppression sync processed %s addresses.', total)
        return total

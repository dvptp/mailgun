# -*- coding: utf-8 -*-
"""Mailgun webhook endpoint.

Mirrors the Stripe-webhook precedent in fatchips_banking: type='http', raw bytes
read off the request, HMAC verified before any work, and make_response() for
explicit status codes. We always ACK 2xx once a valid event is stored (or a
poison event is logged) so Mailgun stops its retry storm; only a failed signature
returns a non-2xx.
"""
import hashlib
import hmac
import json
import logging
import time

from odoo import http
from odoo.http import request

_logger = logging.getLogger(__name__)

# Reject webhook calls whose signed timestamp is older than this (replay guard).
REPLAY_TOLERANCE = 900  # seconds


class MailgunWebhook(http.Controller):

    @http.route('/mailgun/webhook', type='http', auth='public',
                methods=['POST'], csrf=False, save_session=False)
    def mailgun_webhook(self, **kw):
        raw = request.httprequest.get_data()
        try:
            payload = json.loads(raw or b'{}')
        except (ValueError, TypeError):
            return request.make_response('bad payload', status=400)

        if not self._verify(payload.get('signature') or {}):
            _logger.warning('Mailgun webhook: signature verification failed.')
            return request.make_response('invalid signature', status=406)

        event_data = payload.get('event-data') or {}
        try:
            request.env(su=True)['mailgun.event']._process_event(event_data)
        except Exception as e:  # noqa: BLE001 — never 500 back to Mailgun on a logic error
            _logger.exception('Mailgun webhook processing error: %s', e)
        return request.make_response('OK', status=200)

    def _verify(self, signature):
        icp = request.env['ir.config_parameter'].sudo()
        # Path 1 — one-click setup: a shared secret embedded in the webhook URL we
        # registered with Mailgun (?t=...). Only Mailgun and this instance know it,
        # so a matching token authenticates the call. Constant-time compare.
        secret = icp.get_param('mailgun.webhook_secret')
        if secret:
            provided_token = request.httprequest.args.get('t') or ''
            if provided_token and hmac.compare_digest(provided_token, secret):
                return True
        # Path 2 — advanced: verify Mailgun's HMAC signature with the account signing key.
        key = icp.get_param('mailgun.webhook_signing_key')
        token = signature.get('token') or ''
        timestamp = signature.get('timestamp') or ''
        provided = signature.get('signature') or ''
        if not (key and token and timestamp and provided):
            return False
        try:
            if REPLAY_TOLERANCE and abs(time.time() - int(timestamp)) > REPLAY_TOLERANCE:
                return False
        except (TypeError, ValueError):
            return False
        expected = hmac.new(
            key.encode('utf-8'),
            ('%s%s' % (timestamp, token)).encode('utf-8'),
            hashlib.sha256,
        ).hexdigest()
        return hmac.compare_digest(expected, provided)

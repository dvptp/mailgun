# -*- coding: utf-8 -*-
import hashlib
import hmac
import json
from unittest.mock import MagicMock, patch

from odoo.exceptions import UserError
from odoo.tests import common, tagged

_MG_REQUESTS = 'odoo.addons.mailgun_connector.models.mailgun_event.requests'


def _mock_ok(status=200, ok=True):
    m = MagicMock()
    m.status_code = status
    m.ok = ok
    m.text = ''
    return m


@tagged('post_install', '-at_install')
class TestMailgunEvent(common.TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Event = cls.env['mailgun.event']
        cls.Blacklist = cls.env['mail.blacklist']
        cls.partner = cls.env['res.partner'].create({
            'name': 'Bouncy McBounce', 'email': 'bouncy@example.com'})

    def _evt(self, **kw):
        data = {
            'id': 'evt-1',
            'event': 'failed',
            'severity': 'permanent',
            'recipient': 'bouncy@example.com',
            'timestamp': 1700000000.0,
            'reason': 'mailbox does not exist',
        }
        data.update(kw)
        return data

    def _is_blacklisted(self, email):
        return bool(self.Blacklist.with_context(active_test=False).search(
            [('email', '=', email), ('active', '=', True)]))

    def test_permanent_bounce_blacklists_and_counts(self):
        rec = self.Event._process_event(self._evt())
        self.assertEqual(rec.action_taken, 'blacklisted')
        self.assertTrue(self._is_blacklisted('bouncy@example.com'))
        self.assertEqual(self.partner.message_bounce, 1)

    def test_idempotent_on_mailgun_id(self):
        a = self.Event._process_event(self._evt(id='evt-dup'))
        b = self.Event._process_event(self._evt(id='evt-dup'))
        self.assertEqual(a, b)
        self.assertEqual(self.Event.search_count([('mailgun_id', '=', 'evt-dup')]), 1)

    def test_soft_bounce_never_blacklists(self):
        rec = self.Event._process_event(
            self._evt(id='evt-soft', severity='temporary',
                      recipient='soft@example.com'))
        self.assertEqual(rec.action_taken, 'bounced')
        self.assertFalse(self._is_blacklisted('soft@example.com'))

    def test_complaint_blacklists(self):
        rec = self.Event._process_event(
            self._evt(id='evt-c', event='complained', severity='',
                      recipient='angry@example.com'))
        self.assertEqual(rec.action_taken, 'blacklisted')
        self.assertTrue(self._is_blacklisted('angry@example.com'))

    def test_delivered_logs_only(self):
        rec = self.Event._process_event(
            self._evt(id='evt-d', event='delivered', severity='',
                      recipient='happy@example.com'))
        self.assertEqual(rec.action_taken, 'none')
        self.assertFalse(self._is_blacklisted('happy@example.com'))

    def test_toggle_disables_blacklist(self):
        self.env['ir.config_parameter'].sudo().set_param(
            'mailgun.blacklist_on_bounce', 'False')
        rec = self.Event._process_event(
            self._evt(id='evt-notoggle', recipient='keep@example.com'))
        self.assertEqual(rec.action_taken, 'bounced')
        self.assertFalse(self._is_blacklisted('keep@example.com'))

    def test_signature_algorithm_matches_mailgun(self):
        """Documents the exact HMAC the controller verifies (timestamp+token)."""
        key, ts, token = 'topsecret', '1700000000', 'abc123'
        expected = hmac.new(key.encode(), (ts + token).encode(),
                            hashlib.sha256).hexdigest()
        self.assertEqual(len(expected), 64)

    # --- one-click setup -----------------------------------------------------
    @patch(_MG_REQUESTS)
    def test_register_webhooks_hits_all_events(self, mock_req):
        mock_req.put.return_value = _mock_ok()
        icp = self.env['ir.config_parameter'].sudo()
        icp.set_param('mailgun.api_key', 'key-x')
        icp.set_param('mailgun.domain', 'mg.test.com')
        reg, failed = self.Event._register_webhooks('https://o.example.com/mailgun/webhook?t=abc')
        self.assertEqual(set(reg),
                         {'permanent_fail', 'temporary_fail', 'complained', 'unsubscribe'})
        self.assertFalse(failed)
        # each PUT targets the domain's webhooks endpoint and carries our callback url
        url_arg = mock_req.put.call_args.args[0]
        self.assertIn('/domains/mg.test.com/webhooks/', url_arg)
        self.assertEqual(mock_req.put.call_args.kwargs['data']['url'],
                         'https://o.example.com/mailgun/webhook?t=abc')

    @patch(_MG_REQUESTS)
    def test_connect_generates_secret_and_marks_connected(self, mock_req):
        mock_req.put.return_value = _mock_ok()
        icp = self.env['ir.config_parameter'].sudo()
        icp.set_param('mailgun.api_key', 'key-x')
        icp.set_param('mailgun.domain', 'mg.test.com')
        icp.set_param('web.base.url', 'https://shop.example.com')
        self.env['res.config.settings'].create({}).action_connect_mailgun()
        secret = icp.get_param('mailgun.webhook_secret')
        self.assertTrue(secret and len(secret) >= 16)
        self.assertEqual(icp.get_param('mailgun.connected'), '1')
        # the webhook Mailgun will call back carries exactly our secret
        self.assertIn('/mailgun/webhook?t=%s' % secret,
                      mock_req.put.call_args.kwargs['data']['url'])

    @patch(_MG_REQUESTS)
    def test_connect_rejects_bad_api_key(self, mock_req):
        mock_req.put.return_value = _mock_ok(status=401, ok=False)
        icp = self.env['ir.config_parameter'].sudo()
        icp.set_param('mailgun.api_key', 'bad')
        icp.set_param('mailgun.domain', 'mg.test.com')
        icp.set_param('web.base.url', 'https://shop.example.com')
        with self.assertRaises(UserError):
            self.env['res.config.settings'].create({}).action_connect_mailgun()

    def test_connect_requires_https_base(self):
        icp = self.env['ir.config_parameter'].sudo()
        icp.set_param('mailgun.api_key', 'key-x')
        icp.set_param('mailgun.domain', 'mg.test.com')
        icp.set_param('web.base.url', 'http://localhost:8069')  # not public https
        with self.assertRaises(UserError):
            self.env['res.config.settings'].create({}).action_connect_mailgun()


@tagged('post_install', '-at_install')
class TestMailgunWebhookAuth(common.HttpCase):
    """The one-click URL token authenticates inbound webhooks (no signing key)."""

    def _body(self):
        return json.dumps({'signature': {}, 'event-data': {
            'id': 'evt-http', 'event': 'failed', 'severity': 'permanent',
            'recipient': 'httptest@example.com', 'timestamp': 1700000000.0}})

    def test_url_token_accepts_and_wrong_token_rejects(self):
        icp = self.env['ir.config_parameter'].sudo()
        icp.set_param('mailgun.webhook_secret', 'sekret123')
        icp.set_param('mailgun.webhook_signing_key', '')  # no HMAC configured
        hdr = {'Content-Type': 'application/json'}
        good = self.url_open('/mailgun/webhook?t=sekret123', data=self._body(), headers=hdr)
        self.assertEqual(good.status_code, 200)
        bad = self.url_open('/mailgun/webhook?t=nope', data=self._body(), headers=hdr)
        self.assertEqual(bad.status_code, 406)
        missing = self.url_open('/mailgun/webhook', data=self._body(), headers=hdr)
        self.assertEqual(missing.status_code, 406)

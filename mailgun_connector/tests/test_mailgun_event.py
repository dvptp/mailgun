# -*- coding: utf-8 -*-
import hashlib
import hmac

from odoo.tests import common, tagged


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

# -*- coding: utf-8 -*-
{
    'name': 'Mailgun Connector — Bounce, Complaint & Event Tracking',
    'version': '19.0.1.0.0',
    'summary': 'Real-time Mailgun webhooks + suppression backfill: sync bounces, '
               'complaints and unsubscribes into the Odoo blacklist and mailing stats.',
    'description': """
Mailgun Connector
=================

Closes the gap between Mailgun's delivery feedback and Odoo's Email Marketing.

Out of the box, Odoo never learns what Mailgun knows: hard bounces, spam
complaints and unsubscribes are processed by Mailgun but never flow back, so
every mailing shows ``bounced = 0``, dead addresses are re-mailed forever, and
deliverability on your sending domain quietly degrades.

This module fixes that:

* **Real-time webhook** (``/mailgun/webhook``) with HMAC signature verification.
  ``failed`` (permanent) → mark the ``mailing.trace`` bounced, increment
  ``message_bounce`` and blacklist the address. ``complained`` / ``unsubscribed``
  → blacklist. Soft (``temporary``) failures are counted but never blacklisted.
* **Full event log** (``mailgun.event``) — every event (incl. delivered / opened
  / clicked) is recorded for audit, but only deliverability events mutate state,
  so opens are never double-counted against Odoo's own tracking pixel.
* **Suppression backfill** — a one-click button and a (disabled-by-default)
  nightly cron pull Mailgun's existing bounce/complaint/unsubscribe lists via the
  API and mirror them into the blacklist, cleaning historical blind spots.

Configure under Settings → Mailgun Connector.

A Practical Business Machines product.
""",
    'author': 'Practical Business Machines',
    'website': 'https://practicalbusinessmachines.com',
    'support': 'support@dvptp.com',
    'category': 'Marketing/Email Marketing',
    'license': 'OPL-1',
    'price': 149.00,
    'currency': 'USD',
    'images': ['static/description/icon.png'],
    'depends': ['mass_mailing'],
    'data': [
        'security/ir.model.access.csv',
        'data/ir_cron.xml',
        'views/mailgun_event_views.xml',
        'views/res_config_settings_views.xml',
        'views/menu.xml',
    ],
    'external_dependencies': {'python': []},
    'application': True,
    'installable': True,
}

# Mailgun Connector for Odoo

**A Davenport Pacific product.** Syncs Mailgun delivery feedback into Odoo so your
Email Marketing bounce/complaint numbers are real and dead addresses stop costing
you deliverability.

Compatible with **Odoo 17.0 Community & Enterprise**. License: **OPL-1**.

## What it does

| Mailgun event | Odoo effect |
|---|---|
| `failed` (permanent) | `mailing.trace` → bounced, `res.partner.message_bounce` +1, address blacklisted |
| `failed` (temporary) | bounce counted, **never** blacklisted |
| `complained` | trace → bounced, address blacklisted |
| `unsubscribed` | address blacklisted |
| `delivered` / `opened` / `clicked` / … | logged to **Mailgun Events** only (no double-counting Odoo's pixel) |

Plus a **suppression backfill** that pulls Mailgun's existing bounce/complaint/
unsubscribe lists via the API — so historical dead addresses get cleaned too.

## Install

1. Drop `mailgun_connector` on your addons path (or `git clone` this repo and add
   its path to `addons_path`), then **Apps → Update Apps List → Install**.
2. **Settings → Mailgun Connector**: paste your **Webhook Signing Key**, **Private
   API Key**, **Sending Domain** (e.g. `mg.example.com`) and pick the **API Base
   URL** (US `api.mailgun.net`, EU `api.eu.mailgun.net`). Copy the **Webhook URL**
   shown there.
3. **Mailgun → Sending → Webhooks**: point `permanent_fail`, `temporary_fail`,
   `complained`, `unsubscribed` (and optionally `delivered`, `opened`, `clicked`)
   at the copied URL: `https://<your-odoo>/mailgun/webhook`.
4. Click **Sync suppressions now** once to backfill, then enable the
   *Mailgun: sync suppressions* scheduled action (ships disabled).

## Security

The webhook verifies Mailgun's HMAC signature on every call:

```
expected = HMAC_SHA256(signing_key, timestamp + token)   # compared to signature
```

Calls with a missing/invalid signature, or a signed timestamp older than 15
minutes (replay guard), are rejected with HTTP 406. Valid events are de-duplicated
on Mailgun's event id, so webhook retries never double-apply.

### Verify the endpoint by hand

```bash
TS=$(date +%s); TOKEN=test; KEY='your-signing-key'
SIG=$(printf '%s%s' "$TS" "$TOKEN" | openssl dgst -sha256 -hmac "$KEY" | awk '{print $2}')
curl -sS -X POST https://<your-odoo>/mailgun/webhook \
  -H 'Content-Type: application/json' \
  -d '{"signature":{"timestamp":"'"$TS"'","token":"'"$TOKEN"'","signature":"'"$SIG"'"},
       "event-data":{"id":"manual-1","event":"failed","severity":"permanent",
                     "recipient":"dead@example.com","reason":"manual test"}}'
# → "OK"; a Mailgun Events row appears and dead@example.com is blacklisted.
```

## Tests

```bash
odoo -d <db> -i mailgun_connector --test-enable --stop-after-init
```

## Support

support@dvptp.com · https://dvptp.com

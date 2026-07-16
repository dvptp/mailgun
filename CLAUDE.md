# mailgun

Odoo Mailgun connector module (`dvptp/mailgun` → `mailgun_connector`). Part of Chris's project hub.

⛔ **DEPRECATED 2026-07-05 — do NOT reinstall or refresh the API key.** All email goes via
Gmail (Odoo outgoing mail server) now, Amazon SES later. The account/key are dead (a live
`curl` returns 401). Any doc step saying "refresh the Mailgun key" is obsolete.
Uninstalling `mailgun_connector` is **safe as of 2026-07-15** (pbm_marketing 17.0.1.10.0
dropped the manifest dep that used to cascade into uninstalling Growth, the live margin
engine) — but run the gate query per-DB first; see the memory `mailgun-deprecated-use-gmail-then-ses`.
- Status / priorities: **`../PROJECTS.md`** · keys/webhooks: **`../ACCESS.md`** (Mailgun row).
- Context doc: `~/.claude/projects/-home-clazlegion-Documents-Projects/memory/project_mailgun_connector.md`.
- Local: see `README.md` in this folder.

---
id: "fleet-wake"
name: "Fleet wake-up"
trigger: {"cron": "*/15 * * * *", "timezone": "UTC"}
thread: "new"
secrets: []
priority: 2
---
Check this project's active fleet and advance any ready work, reviews, or merges
according to its fleet settings. Edit this file to change the cadence or prompt
and re-run `openwiz loop apply fleet-wake`. To turn it off, pause or remove its
schedule on your host (`room-cli loop pause <loop-id>` on Cloudroom, or disable
or delete `.github/workflows/wizloop-fleet-wake.yml` on GitHub Actions) and keep
an edited note in this file so updates leave it untouched.

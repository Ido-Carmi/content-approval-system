# IDF Confessions — content approval & publishing

Flask app behind https://confessions.party that syncs anonymous confessions from a Google
Form/Sheet, lets the admin approve/deny them, schedules them to the Facebook page with
auto-numbering, cross-posts popular ones to Instagram, and moderates comments with AI.

The full, maintained reference (architecture, flows, config keys, gotchas) is `CLAUDE.md`.

## Run locally

```bash
python3 -m venv venv && venv/bin/pip install -r requirements.txt
venv/bin/python app.py          # dev server on :5000 (needs config.json + credentials.json)
venv/bin/python -m pytest tests # test suite (runs in temp dirs, touches no real data)
```

## Production

- systemd unit `confessions`, runs as user `confessions`, Waitress on 127.0.0.1:5000 behind nginx
- `backup.py` — nightly local snapshot + weekly offsite email (cron)
- `audit_deps.py` — weekly dependency vulnerability check, emails only on findings (cron)

# Fleet MOT and tax reminders

[![CI](https://github.com/vardic-dev/fleet-mot-reminders/actions/workflows/ci.yml/badge.svg)](https://github.com/vardic-dev/fleet-mot-reminders/actions/workflows/ci.yml) [![Licence: MIT](https://img.shields.io/badge/licence-MIT-blue.svg)](LICENSE)

A weekly email or Slack message listing every vehicle in your fleet whose MOT or road tax runs out soon. Put your registrations in a CSV, add a key and a schedule, and you stop finding out at the roadside.

![Dry-run output and the Slack message](docs/screenshot.png)

It uses the [Vardic UK vehicle data API](https://vardic.dev/docs) for the DVLA tax date and the DVSA MOT expiry. Python 3.11+, standard library only.

## Setup

1. **Get a free key:** https://vardic.dev/signup?utm_source=github&utm_medium=starter&utm_campaign=dec-push (the free plan covers 100 lookups a month, no card).
2. Edit `fleet.csv`. One row per vehicle; `label` (or `driver`) is optional:

   ```csv
   reg,label
   AB12CDE,Van 1 - Sam
   TL12OLD,Pool car
   ```

3. Try it without sending anything:

   ```sh
   export VARDIC_API_KEY=vd_test_...   # a sandbox key returns made-up data
   python fleet_reminders.py --dry-run
   python fleet_reminders.py --dry-run --days 45
   ```

   The public sandbox key `vd_test_PublicDocsSandbox0000000000000001` works for `AB12CDE` and `TL12OLD`.

4. Send it, by Slack and/or email:

   ```sh
   export SLACK_WEBHOOK_URL=https://hooks.slack.com/services/...
   export SMTP_HOST=smtp.example.com SMTP_USER=... SMTP_PASSWORD=... EMAIL_TO=fleet@example.com
   python fleet_reminders.py            # sends to whichever channels are configured
   python fleet_reminders.py --slack    # or pick one
   ```

## Options

| Flag | Meaning |
|---|---|
| `csv` | Fleet file (default `fleet.csv`) |
| `--days N` | Remind N days ahead (default 30, or `REMIND_DAYS`) |
| `--dry-run` | Print the digest, send nothing |
| `--email`, `--slack` | Choose channels (default: every channel that is configured) |
| `--always` | Send even when nothing is due |

Expired dates are included and shown first. Registrations that cannot be looked up are listed at the bottom of the digest. The command exits non-zero if a message fails to send.

## Environment variables

| Variable | Use |
|---|---|
| `VARDIC_API_KEY` | Required. Sent as the `x-api-key` header; never logged |
| `SLACK_WEBHOOK_URL` | Slack incoming webhook |
| `SMTP_HOST`, `SMTP_PORT` (587), `SMTP_USER`, `SMTP_PASSWORD`, `EMAIL_FROM`, `EMAIL_TO` | Email over STARTTLS (port 465 uses SSL). `EMAIL_TO` takes a comma-separated list |

## Run it weekly on GitHub Actions

1. Fork or copy this repo (keep it private if the CSV is sensitive).
2. Add repository secrets: `VARDIC_API_KEY`, plus `SLACK_WEBHOOK_URL` and/or `SMTP_HOST`, `SMTP_USER`, `SMTP_PASSWORD`, `EMAIL_FROM`, `EMAIL_TO`.
3. `.github/workflows/reminders.yml` runs every Monday at 07:00 UTC. Use **Run workflow** to run it now, with a custom number of days or as a dry run.

## Tests

```sh
pip install -r requirements-dev.txt
python -m pytest
```

Unit tests run offline. `tests/test_live.py` calls the public sandbox (never counted against a quota) and skips itself if the network is down.

## Licence

MIT, Copyright Vardic. Data from the DVLA and DVSA is provided under the Open Government Licence v3.0 through the Vardic API.

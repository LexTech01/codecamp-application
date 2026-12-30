  # Cellusys CodeCamp Recruitment Platform

A Flask recruitment platform for **Cellusys CodeCamp** — 100% scholarships for talented young adults in Accra, Ghana.

## Quick Start

```bash
cd ~/Desktop/cellusys-application
pip install -r requirements.txt
python3 run.py
```

Open http://localhost:5555

The local `.env` already sets `FLASK_DEBUG=1`, so `run.py` runs in debug mode locally.

## Demo Accounts (local development only)

Demo accounts are seeded **only** in debug mode or when `SEED_DEMO=1`. They are
never created on a production database, so the credentials below are safe to
publish.

| Role    | Email               | Password   |
|---------|---------------------|------------|
| Admin   | admin@cellusys.com  | admin123   |
| Student | student@cellusys.com| student123 |

## Production requirements

Production (Render/Gunicorn) fails fast at startup if any of these are missing,
instead of silently degrading:

- `SECRET_KEY` — random value (forgeable sessions otherwise)
- `DATABASE_URL` — PostgreSQL/Supabase URL (SQLite fallback is disabled outside debug)

### Browser notifications

Admins and students can opt in to browser notifications from their dashboards. Push delivery
requires HTTPS, an active Celery worker/beat process, and these server-only
environment variables:

- `VAPID_PUBLIC_KEY` — the URL-safe public key used by the browser
- `VAPID_PRIVATE_KEY` — the matching private key (a PEM path available to the
  app or a base64-encoded DER key)
- `VAPID_SUBJECT` — a `mailto:` contact for the push service

Generate and store one VAPID key pair in the deployment's secret manager; never
put the private key in frontend code or commit it. Apply the database migration
with `flask db upgrade` before deploying. Admins must enable notifications
separately in each browser/device. Desktop browsers can notify without
installing the portal; iPhone/iPad web push requires adding the site to the
Home Screen first. OS/browser notification settings can still block delivery.
On Render's Free web plan, the service can sleep when idle; the worker and
schedule run inside that service, so scheduled reminders and push delivery may
be delayed or paused while it sleeps. Reliable scheduled delivery requires an
always-on service or an external scheduler/worker.

Generate a key pair with Node.js. This is independent of the broken Python
3.15 CFFI environment:

```powershell
New-Item -ItemType Directory -Force "$env:USERPROFILE\cellusys-vapid"
Set-Location "$env:USERPROFILE\cellusys-vapid"
npx --yes web-push generate-vapid-keys --json
Set-Location D:\Users\CodeCamp PC8A\Desktop\cellusys-application
```

The command prints one JSON object containing `publicKey` and `privateKey`.
The values must come from the same generated pair:

- Set Render `VAPID_PUBLIC_KEY` to `publicKey`.
- Set Render `VAPID_PRIVATE_KEY` to `privateKey`.
- Set Render `VAPID_SUBJECT` to a valid contact such as
  `mailto:admin@cellusyscodecamp.org`.

The private key is a server secret. Do not add it to Git, paste it into
frontend code or browser JavaScript, or publish it in screenshots or logs.
If Render Secret Files are preferred, save the private PEM/key locally and
upload it as a Secret File, then set `VAPID_PRIVATE_KEY` to that file's mounted
path. The key printed by `web-push` can also be stored directly in the Render
secret environment variable.

Changing the VAPID private/public pair invalidates existing push subscriptions.
After changing the pair, redeploy, then ask each admin and student to turn
alerts off and on again in their browser.

The portal keeps its in-app notices and existing student emails. Browser alerts
work for both admins and students:

- Students receive test results, stage changes, interview booking confirmations,
  approvals, cancellations, and 24-hour/2-hour interview reminders.
- Admins receive new applications, booking changes, assigned-interviewer
  reminders, and the daily pending-review reminder.

### Installable PWA

The whole portal is installable as a PWA on supported desktop and mobile
browsers. It uses HTTPS, a root-scoped service worker, and a shared manifest.
Chrome and Edge show an **Install app** button when the browser’s install
criteria are met. iPhone/iPad users add the site through **Share → Add to Home
Screen**.

The PWA includes an offline fallback page, but forms and live admissions data
still require a network connection. Submit, assessment, interview, and admin
actions are not queued while offline.

The Render blueprint uses a paid Starter web service with a 1 GB persistent
disk mounted at `/var/data`. Announcement and gallery uploads are stored in
`/var/data/uploads` and `/var/data/gallery`; keep these paths on the persistent
disk in production. Files from earlier ephemeral deployments are not copied
automatically, so migrate any existing uploads before redeploying if they must
be retained.

## Reseed Database (optional)

Core content (assessment, questions, announcements, cohorts) is seeded on the
first boot in any environment. Demo users and interview slots are added only
when running in debug mode or with `SEED_DEMO=1`. To refresh everything after
theme updates:

```bash
rm instance/cellusys.db
python3 run.py
```

## Location & Contact

- **CodeCamp GH:** Musuku Roundabout, Accra, Ghana
- **Head Office:** Cellusys Ltd, 7 Bachelors Walk, Dublin D01NH93, Ireland
- **Phone:** +233 24 123 4567
- **Web:** https://www.cellusyscodecamp.org

## Programs

- Software Engineering (9 months)
- Networking and Telecom (3 months track)

## Assets

Images and video are sourced from the original Cellusys CodeCamp startup site (`codecamp-application/assets`).

## Stack

Flask, Jinja2, SQLAlchemy, Flask-Login, SQLite, Vanilla JS, Custom CSS (Poppins / Inter / Share Tech, Cellusys blue `#004AAD`)
# Google Sheets applicant mirror

The app can mirror each submitted application into one Google Sheets tab named
`Applicants`. It updates the row when an application is edited, an exam attempt
is completed, or an interview booking/status changes. `Application ID` is the
row key. Google Sheets remains a read-only mirror of the app's database.

To connect it in Render:

1. Create a Google Cloud service account and enable the Google Sheets API.
2. Create the destination spreadsheet and share it with the service account's
   `client_email` as an Editor. The app will create the `Applicants` tab if it
   does not exist.
3. Add these Render environment variables: `GOOGLE_SHEETS_ENABLED=true`,
   `GOOGLE_SHEETS_SPREADSHEET_ID` (the ID from the spreadsheet URL),
   `GOOGLE_SHEETS_TAB=Applicants`, and `GOOGLE_SHEETS_CREDENTIALS_JSON`
   (the complete service-account JSON). Keep the JSON only in the private
   environment settings; do not commit it.
4. After deployment, run `flask --app run.py sync-applicants-to-google-sheet`
   once from the Render Shell to backfill and reconcile existing submitted
   applications. Later changes sync through the Celery task queue with retries.

The sheet includes date of birth and other application information, so share it
only with staff who are allowed to see applicant records.

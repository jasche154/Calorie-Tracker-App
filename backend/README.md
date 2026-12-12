# Backend

FastAPI + SQLAlchemy/SQLite. Run from this folder with the project venv (see the root README).

## Running locally

Accounts sign in with a one-time code sent by email. On your own machine, start the server with
`DEV_MODE=1`: the code is then written to the server log instead of being emailed, and the session
cookie works over plain http.

```bash
DEV_MODE=1 venv/Scripts/python -m uvicorn main:app --reload --port 8000        # bash
$env:DEV_MODE = "1"; venv/Scripts/python -m uvicorn main:app --reload --port 8000   # PowerShell
```

The first account created in `DEV_MODE` takes over any data logged before accounts existed.

## Running where other people can reach it

Leave `DEV_MODE` unset. Then:

| Setting | Purpose |
|---|---|
| `SMTP_HOST`, `SMTP_PORT` (587), `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM` | Mail server for sign-in codes. Without `SMTP_HOST` nobody can sign in; codes are never logged. |
| HTTPS | Required: cookies are marked `Secure`. |
| `ADOPT_EXISTING_DATA_FOR` | The one email address that receives data logged before accounts existed. Unset means nobody does. |
| `FRONTEND_ORIGINS` | Allowed CORS origins when the frontend is on another origin. |
| `DATABASE_URL` | Database location (default `calorie_tracker.db` in this folder). |

Sign-in codes are rate limited per hour (5 per caller and address, 20 per email address, 30 per
caller). This bounds how much mail the app can be made to send; it does not stop someone with
several network addresses from using up an email address's 20 and keeping its owner from getting a
code for up to an hour.

Behind a reverse proxy, start uvicorn with `--proxy-headers --forwarded-allow-ips=<proxy address>` and make
the proxy overwrite `X-Forwarded-For`; the sign-in rate limits use the client address. If the
proxy does not pass it on, every caller looks local, the server logs a warning, and all of them share
one allowance of 100 codes an hour. Run a single worker:
database upgrades at startup are not safe to run from two processes at once.

## Database changes

The schema is managed by Alembic and upgraded automatically at startup (`migrate.py`), keeping a
`*.pre-migration.db` copy of the previous state. To change it, edit `models.py`, then:

```bash
venv/Scripts/python migrate.py
venv/Scripts/python -m alembic -c alembic.ini revision --autogenerate -m "what changed"
```

Review the generated file in `migrations/versions/` and commit it with the model change.

## Training

`workouts.py` is the pure planner; `training_plans.py` keeps each person's state around it and
`routers/training.py` / `routers/workout_log.py` expose it under `/api/training`:

- `GET/PUT /preferences`: what the app is used for, lifting experience, days a week, equipment. Never
  set means the defaults (everything, beginner, 3 days, bodyweight only), so onboarding can be skipped.
- `GET /plan`: the stored plan with each exercise's display data, the person's thumb, and the next
  targets from their own log. It is rebuilt when what it was built from changes (preferences, profile
  goal, turning 18). A rebuild keeps each swap where the new plan has the same day and pattern and the
  exercise still fits; when it cannot, or the days change, `rebuilt_because` says why in one line
  (`built_at` identifies the build, so a screen can show it once). `POST /plan/rebuild` starts over.
  If every lift that fits was thumbed down, the plan is built with some of them back and a note says so.
- `POST /plan/slots/{slot_id}/swap` with `{"exercise_id": <the one being replaced>}`: the next exercise
  that slot has not shown yet; 409 when none is left or the plan no longer has that exercise there.
- `PUT /exercises/{id}/rating`: `up`, `down` or `null`. A thumbs-down swaps the exercise out of the plan.
  `GET /ratings` lists every thumb, so one can be cleared without the exercise being in the plan.
- `POST/GET /sessions`, `DELETE /sessions/{id}`, `GET /consistency`: the workout log. Weights are kg.
  At most 10 workouts a day and 5,000 in all per person (409 beyond that).

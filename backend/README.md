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

## Evidence library

The app keeps a library of screened research papers (metadata and links from PubMed, never abstract
text) and refreshes it by itself. Nobody has to run anything:

- When the app starts, and then once an hour while it runs, a background thread checks whether a
  refresh is due. One is due 7 days after the last refresh in which everything worked. After any
  other attempt (no network, one topic failing, the re-check failing) it is tried again 6 hours later.
- A refresh searches every topic back to the last complete refresh plus a margin (30 days as a
  rule, up to 365 after a long gap), screens and stores what is new, and looks up papers it accepted
  earlier to catch any that have since been retracted or flagged: up to 1000 a run, the longest
  unchecked first.
- It never runs inside a request and cannot stop the app from starting. Only one refresh runs at a
  time, whatever starts it: a run holds a lock for as long as it lasts (an exclusive transaction on
  `<database>.refresh-lock.db`, next to the database), and a second worker or the script is turned
  away while it is held. The lock goes when its process ends, however it ends, so a crashed run
  never holds the next one off; its row is closed as failed by the next run.
- Every run is a row in `refresh_runs`, closed on every way out (Ctrl-C included): per-topic counts,
  errors, papers re-checked, retracted and not found, and any topic whose search stopped at the
  1000-result cap. A failed topic does not stop the others. A run with a failed topic is partial:
  it is logged as a warning with its errors and tried again after 6 hours. A capped topic does not
  make a run partial (trying again would read the same first 1,000 results); it is logged and reported.
  `GET /api/evidence/status` reports the last finished attempt, its status, the topics it could
  not search (`failing_topics`) and those it could not read to the end (`capped_topics`), next to
  `last_refreshed_at`, which only moves when everything worked.
- A stored paper that PubMed does not return three runs in a row leaves the library as "gone". It
  is still looked up after that and comes back when PubMed returns it, so a fault at PubMed can
  hide a paper for a while but never loses it. A lookup that fails, or answers for none of the
  papers asked for, is an error in the run and counts towards nothing.
- "Screened" means checked by rule for type and status (a guideline, meta-analysis or systematic
  review, in a journal, about people, not retracted). The app does not read or judge findings, and
  a refresh never changes a number the app gives people. A number can only change through
  `guideline_audit.apply_guideline_update`, which enforces each guideline's safe range and ordering,
  needs sources that are accepted papers on the guideline's own topic, and writes the
  `guideline_changes` audit table. Nothing calls it yet, and it refuses every number that code
  still holds as its own constant.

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

## Evidence library

The app keeps a library of screened research papers (metadata and links from PubMed, never abstract
text) and refreshes it by itself. Nobody has to run anything:

- When the app starts, and then once an hour while it runs, a background thread checks whether the
  last successful refresh is more than 7 days old. If so it searches every topic over the last 30
  days, screens and stores what is new, and looks up the papers it accepted earlier to catch any
  that have since been retracted or flagged.
- It never runs inside a request and cannot stop the app from starting. Only one refresh runs at a
  time. Without network access the run is recorded as failed and tried again 6 hours later.
- "Screened" means checked by rule for type and status (a guideline, meta-analysis or systematic
  review, in a journal, about people, not retracted). The app does not read or judge findings, and
  a refresh never changes a number the app gives people. A number can only change through
  `evidence_store.apply_guideline_update`, which enforces each guideline's safe range and ordering
  and writes the `guideline_changes` audit table; nothing calls it yet.

| Setting | Purpose |
|---|---|
| `EVIDENCE_REFRESH` | `off` (or `0`, `false`, `no`) switches the automatic refresh off. Default: on. The tests switch it off. |
| `NCBI_TOOL`, `NCBI_EMAIL` | How the app identifies itself to PubMed, as NCBI asks. Set a real contact address for real use. |
| `NCBI_API_KEY` | Optional; raises PubMed's limit from 3 to 10 requests a second. |

To refresh by hand, or from cron / Task Scheduler instead of the built-in check:

```bash
venv/Scripts/python scripts/refresh_evidence.py           # only if a refresh is due (the rule above)
venv/Scripts/python scripts/refresh_evidence.py --force   # now; use this from a weekly cron job
```

Neither form starts a refresh while another is running. See `data/README.md` for what the library
is and is not, and the credit PubMed data needs wherever papers are listed.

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

## Weekly check-in

`GET /api/checkin` (optional `today`, the browser's date) sums up the last 7 days from the person's own
logs and gives at most one suggestion. It is plain code (`checkin.py`, pure functions): no AI, nothing
stored, nothing sent anywhere. The suggestion is the first that applies, in this order:

1. ease off, for an adult whose weight trend fell by more than 1% of body weight in a week (with a
   line about talking to a doctor if that was not intended),
2. log a few more days, when fewer than 3 of the 7 days have food logged,
3. eat more, when most logged days were more than 15% under the calorie minimum (1,500 kcal for men,
   1,200 for women, or maintenance when that is lower), whatever the goal, with a line about talking
   to a doctor and one about partly logged days,
4. protein, when the average is under 80% of the target,
5. calories, for an adult whose logged days were mostly more than 15% off target in the direction that
   works against their goal,
6. training, when more than one planned session was missed,
7. otherwise "keep going".

Every threshold is a named constant at the top of `checkin.py` with its reason. A suggestion that rests
on a number from `data/guidelines.json` carries the guideline keys, which is what the "Sources" link in
the app opens. With food logged on at least 10 of the last 14 days and 3 weigh-ins in each week, the
answer also has `estimate`: a rough range for maintenance calories from the person's own data. It is
information only and never changes a target.

Under 18 the check-in has no weight trend, no calorie or ease-off suggestion and no estimate. The
eat-more suggestion is the exception: it is worded without numbers and points to a parent or a doctor. Someone who
uses the app only for nutrition is not held to a training plan, and someone here only to train is not
asked to log food.

## AI section (off by default)

The app works fully without AI, and that is how it ships. The AI section exists only when the operator
sets both settings below; otherwise every AI route answers `404 Not available` and the app shows nothing
about AI.

| Setting | Purpose |
|---|---|
| `AI_FEATURES` | `on` switches the AI section on. Anything else, or unset, is off. |
| `ANTHROPIC_API_KEY` | The key for Anthropic's API. Without it the section stays off even with `AI_FEATURES=on` (a warning is logged at startup). Set it in the environment, never in a file that is committed. |
| `AI_MODEL` | Model id, default `claude-fable-5-2`. Use a current model that accepts `output_config.effort`. |
| `AI_MAX_QUESTIONS_PER_DAY` | Questions a day from everyone together, default 500. Past it the coach says to come back tomorrow. This is the ceiling on the bill however many accounts sign up; also set a spend limit on the key itself. |

**Before switching it on, know what it does:**

- It sends data to a third party. For each photo a person chooses to have read, Anthropic receives that
  photo and nothing about the person (see "Food photos and labels" below). For each question, Anthropic receives: the question as typed; the
  person's goal and pace, daily targets (calories, protein, fat, carbs, fiber, water, maintenance, planned
  weekly change) and calorie floor; their check-in summary for the last 7 days (days logged, average
  calories and protein, change in the weight trend, workouts done and planned, the app's suggestion, and
  the maintenance estimate when there is one); their training choices (what they use the app for,
  experience, days a week, equipment); and the app's own guideline summaries with source titles. It never
  sends the email address, date of birth, age, body weight, food entries or anything from an earlier
  question. Sex, age, height and weight are not sent as such, but the targets and the calorie floor are
  worked out from them and could be used to estimate them; the disclosure people agree to says so. Check this list against your privacy notice and Anthropic's terms, including their data
  retention: `claude-fable-5-2` is not available to organizations with zero data retention.
- It costs money, and the bill is the operator's. Each question is one API call capped at 2,000 output
  tokens; each person can ask 20 questions a day (`ai_access.MAX_QUESTIONS_PER_DAY`), counted whether or
  not the call succeeds, one question at a time, and everyone together `AI_MAX_QUESTIONS_PER_DAY`.
  Reading a photo is one call too and takes 2 of the person's 20 (`ai_access.PHOTO_COST`).
  Known limit: the counts live with the account, so deleting an account and signing up again starts a new
  20 and drops that person's questions from the day's total. Set a spend limit on the key as well.
  At most 8 questions are at the provider at once (`routers/ai.MAX_CALLS_IN_FLIGHT`), so a slow provider
  cannot stall the rest of the app; beyond that the coach says it is busy.
- It is general information, not medical advice. The fixed rules sent with every question
  (`ai_coach.RULES`) say so, and tell the model to stop coaching and point to a doctor, or to emergency
  services or a crisis line, when a message calls for that. A model can still get things wrong.

Who can use it, even when it is on (`ai_access.py`):

- Nobody under 18. For them the section does not exist: the status says unavailable and the routes
  answer 404, checked on every request from the account's date of birth.
- Adults only after opting in to the exact disclosure text (`ai_access.DISCLOSURE`), with
  `PUT /api/ai/consent {"accept": true, "disclosure": "<the text shown>"}`; a text that is no longer the
  current one is refused with 409, so a yes is only recorded for wording the person saw. The time of consent is stored, is part of the account export, and
  is deleted with the account. A hash of the text is stored with it: change `DISCLOSURE` (which must happen
  whenever what `ai_coach.py` or `food_photo.py` sends changes) and everyone is asked again before anything
  more is sent. `DELETE /api/ai/consent` opts out again at any time.

Routes: `GET /api/ai/status` (always answers: `available`, `opted_in`, and the `disclosure` to show),
`PUT`/`DELETE /api/ai/consent`, `POST /api/foods/recognize` (photos, below), and `POST /api/ai/coach {"question": "...", "today": "YYYY-MM-DD"}` which
returns `{"answer", "notice"}`. One question, one answer: no conversation is kept, on the server or sent
back to the model. The question is 3 to 500 characters and travels only as the user message, so it cannot
replace the rules; an answer that is empty, cut off, refused or longer than 1,500 characters is dropped
and the person gets a calm 502. The same 502 covers every provider failure, with no provider text in it.

`ai_provider.ask_claude(system, content)` is the only code that calls Anthropic (the Messages API over
`httpx`, 30 second timeout; `httpx` honours `HTTPS_PROXY`, so with a proxy set the key and the data
pass through it). Routes get it through the `get_ai_provider` dependency, which the tests
replace, so no test touches the network. It never logs the key, what was sent or what came back.

### Food photos and labels

`POST /api/foods/recognize?kind=label|food` reads one photo. The body is the image itself (not a form
upload) with `Content-Type: image/jpeg`, `image/png` or `image/webp`. It sits behind the same switch and
consent as the coach: 404 where AI is not available, 403 until the person has opted in to the current
disclosure. The app offers it on the Today tab, next to the food search, to people who opted in.

At the door (`routers/foods.read_photo`), before anything is counted or sent: the type has to be one of
the three, the first bytes have to be that format's signature, the body may be at most 3 MB
(`food_photo.MAX_IMAGE_BYTES`; refused from `Content-Length` and again while reading, so a body that
lies about its length is cut off there) and may not be empty. The photo is held in memory for the one
request. It is never written to disk, never stored and never logged. The app scales each photo down to
1,568 px on its long edge and re-encodes it as JPEG before uploading (`frontend/src/photo.js`), which
also leaves the location and the other details a camera adds behind; a client that calls the API
directly skips that step, so the server does not rely on it.

Then the same gates as the coach, in the same order: everyone's ceiling for the day, one call per person
at a time and 8 for the whole app, and the person's own allowance. A photo is several times the tokens
of a typed question, so it takes 2 of the day's 20 questions (`ai_access.PHOTO_COST`), in one atomic
update that never goes over the limit: with 1 question left a photo is refused and the question stays.
Like a question, it counts whether or not the reading works.

What is sent to Anthropic is the photo, one fixed line of text and a fixed system prompt
(`food_photo.RULES`): nothing about the person. The reply is treated as untrusted input, because whatever
is printed on a label reaches the model. It is parsed strictly into a small schema with length caps and
numeric bounds, unknown keys are ignored, and a reply that does not fit becomes a plain
"nothing could be read from that photo" (422). Nothing in the reply can change what the route does.

- `kind=label`: the model copies the label out as JSON, per 100 g when the label has that column and
  otherwise per serving with the serving's weight. Our code, not the model, converts per-serving values
  to per 100 g, and the result has to pass the same `FoodIn` rules as a food typed in. It comes back as
  `{"kind": "label", "draft": {...}, "notice"}`. Nothing is stored: the app shows the draft in the
  custom-food form to check against the label, and saving it is the ordinary `POST /api/foods`.
- `kind=food`: the model only names what it sees (at most 5 foods) with a rough gram estimate each. It
  is told never to give calories, and any it gives anyway are dropped. Each name goes through the
  existing food search (cache first, then Open Food Facts), and the answer is
  `{"kind": "food", "items": [{"name", "grams", "candidates": [...]}], "notice"}` with up to 3 foods from
  the food database per item; an item nothing matches has no candidates. The numbers always come from
  the food database. Nothing is logged: the person picks the match, corrects the amount and adds each
  row with the ordinary `POST /api/log`.

One thing to know: a food's name from a meal photo is a search like any typed one, so it goes to Open
Food Facts and is kept in the shared search cache, not linked to the person. The photo, the estimated
amounts and a label's reading are kept nowhere.

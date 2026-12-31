# Report API — my first background job

A small FastAPI service whose slow work happens in a **background job**. You ask for a report, the API answers **instantly** with `202 Accepted` and an id, and a background function does the 8 seconds of work. A status endpoint tells you when the report is ready. A **cron job** also runs every minute on the clock alone, with no request at all. The jobs run on **Inngest**, which handles the queue, the worker and the retries, and shows every run in a dashboard.

> FlyRank Internship · Backend AI Engineering · Week 4 · Assignment A7 "Your first background job"

```
POST /reports  ──►  202 {"id": "...", "status": "pending"}     (in milliseconds)
      │
      └─ event "report/requested" ──► make-report: sleep 8 s ──► build-report ──► status "done"

GET /reports/{id}  ──►  "pending" ... "pending" ... "done" + result      (polling)

every minute ──► heartbeat: "Heartbeat: 0 pending, 1 done, 0 failed"
```

## How to run it (two terminals)

You need Python 3.10+ and Node.js (for `npx`).

```bash
pip install -r requirements.txt
```

**Terminal 1 — the API:**

```bash
INNGEST_DEV=1 uvicorn main:app --reload
```

**Terminal 2 — the Inngest Dev Server (the worker + dashboard):**

```bash
npx inngest-cli@latest dev -u http://localhost:8000/api/inngest
```

Open the dashboard at **http://localhost:8288**. The API docs are at http://localhost:8000/docs.

## Endpoints

| Method | Path | What it does | Status |
|---|---|---|---|
| GET | `/health` | Health check | 200 |
| POST | `/reports` | Body `{"topic": "cats"}`: saves the order, starts the background job, answers at once | **202**, or 400 if `topic` is missing |
| GET | `/reports/{id}` | Report status: `pending`, then `done` + result (or `failed`) | 200, or 404 |

## Background functions

| Function | Started by | What it does |
|---|---|---|
| `say-hello` | event `test/hello` | Sleeps 5 s, returns "Hello from the background!" (Stage 1 check) |
| `make-report` | event `report/requested` | Step `do-the-slow-work` (8 s sleep), then step `build-report` saves the result. `retries=2` |
| `heartbeat` | cron `* * * * *` (every minute) | Logs one line: how many reports are pending, done and failed |

## Proof: 202 now, the result later

```
$ time curl -i -X POST http://localhost:8000/reports -H "Content-Type: application/json" -d '{"topic":"cats"}'
HTTP/1.1 202 Accepted
{"id":"d6fd712d","status":"pending"}
real    0m0.016s                         <- 16 milliseconds

$ curl http://localhost:8000/reports/d6fd712d          # straight away
{"id":"d6fd712d","topic":"cats","status":"pending"}

$ curl http://localhost:8000/reports/d6fd712d          # ~10 seconds later
{"id":"d6fd712d","topic":"cats","status":"done","result":{"title":"Report on cats",
 "summary":"Everything you wanted to know about cats, made in the background.",
 "finished_at":"2026-12-31T06:54:46.811142+00:00"}}
```

The request is fast even though the work is slow. "First pending, then done" is called **eventual consistency**.

## Retries vs. bad input (Stage 3)

A report with topic `"fail"` makes the `build-report` step throw an error. Inngest retried it automatically with longer and longer waits (**backoff**): 3 attempts in total over about 1.5 minutes, then the run ended **Failed**, and an `on_failure` handler marked the report `failed` so the client can see it.

> **A missing topic is rejected at the door with 400 and no job is created, because retrying can only fix a bad *moment* (a network blip, a busy service), never bad *input*: a request without a topic would fail the same way every time.**

## Cron (Stage 4)

`heartbeat` runs on the schedule `* * * * *` (every minute, for testing only) and logs, for example, `Heartbeat: 0 pending, 1 done, 0 failed`.

- **Every day at 08:00** would be `0 8 * * *`.
- **Every Sunday at 22:00** would be `0 22 * * 0`.

Cron usually runs in **UTC** on servers, so `0 8 * * *` means 13:30 in India unless a timezone is set (Inngest accepts a prefix like `TZ=Asia/Kolkata 0 8 * * *`).

## Dashboard screenshots

All three functions: completed `make-report` runs, the **Failed** run and its failure handler, the `heartbeat` cron runs one minute apart, and `say-hello`:

![Inngest dashboard: all runs](docs/dashboard-runs.png)

The failed `make-report` run: `do-the-slow-work` finished, then `build-report` failed with **2 retries** (3 attempts), and the run ended Failed:

![The failed run with its retries](docs/dashboard-failed-run.png)

A completed `make-report` run with its two steps:

![A completed report run](docs/dashboard-completed-report.png)

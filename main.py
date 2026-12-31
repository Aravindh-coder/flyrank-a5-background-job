"""Report API — slow work in background jobs with Inngest (FlyRank Backend AI, A7).

Run it:  INNGEST_DEV=1 uvicorn main:app --reload
"""
import asyncio
import datetime
import logging
import time
import uuid
from pathlib import Path

import inngest
import inngest.fast_api
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from pydantic import BaseModel

logger = logging.getLogger("uvicorn.error")

# The Inngest client: our "assistant who works in a separate room".
# is_production=False talks to the local Dev Server (no account, no keys).
inngest_client = inngest.Inngest(app_id="report-api", is_production=False, logger=logger)

# The report "database": a dictionary in memory (forgets everything on restart,
# same lesson as A1; that is fine here).
reports: dict[str, dict] = {}

OUTBOX = Path(__file__).resolve().parent / "outbox"


# ---------- Background functions ----------

@inngest_client.create_function(fn_id="say-hello", trigger=inngest.TriggerEvent(event="test/hello"))
async def say_hello(ctx: inngest.Context) -> str:
    await ctx.step.sleep("wait-a-moment", datetime.timedelta(seconds=5))
    return "Hello from the background!"


async def mark_failed(ctx: inngest.Context) -> None:
    """Runs once all retries are used up: record the failure so the client can see it."""
    original = ctx.event.data.get("event", {}).get("data", {})
    report = reports.get(original.get("id"))
    if report is not None:
        report.update(status="failed", error="The report could not be made after 3 attempts.")


@inngest_client.create_function(
    fn_id="make-report",
    trigger=inngest.TriggerEvent(event="report/requested"),
    retries=2,              # 1 try + 2 retries = 3 attempts, then the run is Failed
    on_failure=mark_failed,
    # Extra: at most 2 reports are worked on at the same time; the rest wait in line.
    concurrency=[inngest.Concurrency(limit=2)],
)
async def make_report(ctx: inngest.Context) -> dict:
    report_id = ctx.event.data["id"]
    topic = ctx.event.data["topic"]

    # Step 1: real (simulated) work that holds a worker for 3 seconds.
    # Finished steps are saved by Inngest, so after a crash this step is NOT run again.
    async def gather_data() -> dict:
        logger.info(f"gather-data running for report {report_id}")
        await asyncio.sleep(3)
        return {"sources": 3, "topic": topic}

    data = await ctx.step.run("gather-data", gather_data)

    # Step 2: a stand-in for real slow work (an AI call, a big export...).
    await ctx.step.sleep("do-the-slow-work", datetime.timedelta(seconds=8))

    # Step 3: build the result and save it.
    async def build_report() -> dict:
        # The in-memory dict is empty after a server restart, but the job survives:
        # re-create the entry from the event so the job can finish anyway.
        report = reports.setdefault(report_id, {"id": report_id, "topic": topic, "status": "pending"})
        if report["status"] == "done":
            # Extra: idempotency. The same event arrived twice: don't build it again.
            logger.info(f"build-report skipped: report {report_id} is already done")
            return report["result"]
        if topic == "fail":
            raise RuntimeError("The report oven is broken!")
        result = {
            "title": f"Report on {topic}",
            "summary": f"Everything you wanted to know about {topic}, "
                       f"from {data['sources']} sources, made in the background.",
            "finished_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        }
        report.update(status="done", result=result, done_at=time.time())
        logger.info(f"build-report built report {report_id}")
        return result

    result = await ctx.step.run("build-report", build_report)

    # Step 4 (extra): "email" the result. Writing a file stands in for sending mail.
    async def send_email() -> str:
        OUTBOX.mkdir(exist_ok=True)
        path = OUTBOX / f"{report_id}.txt"
        path.write_text(f"To: you@example.com\nSubject: {result['title']}\n\n{result['summary']}\n")
        return str(path)

    await ctx.step.run("send-email", send_email)
    return result


@inngest_client.create_function(fn_id="heartbeat", trigger=inngest.TriggerCron(cron="* * * * *"))
async def heartbeat(ctx: inngest.Context) -> dict:
    """No request, no event: the clock alone starts this, every minute.
    (Every minute is only for testing; a real one would run daily, e.g. "0 8 * * *".)"""
    counts = {status: sum(1 for r in reports.values() if r["status"] == status)
              for status in ("pending", "done", "failed")}
    line = f"Heartbeat: {counts['pending']} pending, {counts['done']} done, {counts['failed']} failed"
    ctx.logger.info(line)
    return {"summary": line, **counts}


@inngest_client.create_function(fn_id="cleanup", trigger=inngest.TriggerCron(cron="*/5 * * * *"))
async def cleanup(ctx: inngest.Context) -> dict:
    """Extra: taking out the trash. Every 5 minutes, delete reports that have been
    done for more than 10 minutes. Cron's most common real job."""
    cutoff = time.time() - 10 * 60
    old = [rid for rid, r in reports.items() if r["status"] == "done" and r.get("done_at", 0) < cutoff]
    for rid in old:
        del reports[rid]
    ctx.logger.info(f"Cleanup: removed {len(old)} old report(s)")
    return {"removed": len(old)}


# ---------- The API ----------

app = FastAPI(title="Report API", version="1.0")


class ReportRequest(BaseModel):
    topic: str | None = None


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/reports", status_code=202)
async def request_report(body: ReportRequest):
    """The fast door: save the order, hand the slow work to a background job,
    answer 202 straight away. This endpoint does NO slow work itself."""
    if not (body.topic or "").strip():
        # Wrong input is rejected at the door: no job, no retries.
        return JSONResponse(status_code=400, content={"error": "Field 'topic' is required"})
    report_id = uuid.uuid4().hex[:8]
    reports[report_id] = {"id": report_id, "topic": body.topic, "status": "pending"}
    await inngest_client.send(inngest.Event(name="report/requested",
                                            data={"id": report_id, "topic": body.topic}))
    return {"id": report_id, "status": "pending"}


@app.get("/reports")
def list_reports():
    """Extra: the control panel. Every report and its status."""
    return [public(r) for r in reports.values()]


@app.get("/reports/{report_id}")
def get_report(report_id: str):
    """The status endpoint: 'pending' first, later 'done' with the result."""
    report = reports.get(report_id)
    if report is None:
        return JSONResponse(status_code=404, content={"error": f"Report {report_id} not found"})
    return public(report)


def public(report: dict) -> dict:
    """What clients see (hide the internal done_at timestamp used by cleanup)."""
    return {k: v for k, v in report.items() if k != "done_at"}


# Serves our functions at /api/inngest so the Dev Server can find and run them.
inngest.fast_api.serve(app, inngest_client, [say_hello, make_report, heartbeat, cleanup])

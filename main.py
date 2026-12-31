"""Report API — slow work in background jobs with Inngest (FlyRank Backend AI, A7).

Run it:  INNGEST_DEV=1 uvicorn main:app --reload
"""
import datetime
import logging
import uuid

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


# ---------- Background functions ----------

@inngest_client.create_function(fn_id="say-hello", trigger=inngest.TriggerEvent(event="test/hello"))
async def say_hello(ctx: inngest.Context) -> str:
    await ctx.step.sleep("wait-a-moment", datetime.timedelta(seconds=5))
    return "Hello from the background!"


@inngest_client.create_function(fn_id="make-report", trigger=inngest.TriggerEvent(event="report/requested"))
async def make_report(ctx: inngest.Context) -> dict:
    report_id = ctx.event.data["id"]
    topic = ctx.event.data["topic"]

    # Step 1: a stand-in for real slow work (an AI call, a big export...).
    await ctx.step.sleep("do-the-slow-work", datetime.timedelta(seconds=8))

    # Step 2: build the result and save it.
    async def build_report() -> dict:
        result = {
            "title": f"Report on {topic}",
            "summary": f"Everything you wanted to know about {topic}, made in the background.",
            "finished_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        }
        reports[report_id].update(status="done", result=result)
        return result

    return await ctx.step.run("build-report", build_report)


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
    report_id = uuid.uuid4().hex[:8]
    reports[report_id] = {"id": report_id, "topic": body.topic, "status": "pending"}
    await inngest_client.send(inngest.Event(name="report/requested",
                                            data={"id": report_id, "topic": body.topic}))
    return {"id": report_id, "status": "pending"}


@app.get("/reports/{report_id}")
def get_report(report_id: str):
    """The status endpoint: 'pending' first, later 'done' with the result."""
    report = reports.get(report_id)
    if report is None:
        return JSONResponse(status_code=404, content={"error": f"Report {report_id} not found"})
    return report


# Serves our functions at /api/inngest so the Dev Server can find and run them.
inngest.fast_api.serve(app, inngest_client, [say_hello, make_report])

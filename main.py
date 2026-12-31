"""Report API — slow work in background jobs with Inngest (FlyRank Backend AI, A7).

Run it:  INNGEST_DEV=1 uvicorn main:app --reload
"""
from fastapi import FastAPI

app = FastAPI(title="Report API", version="1.0")


@app.get("/health")
def health():
    return {"status": "ok"}

"""Checks the API's own rules. Inngest's send() is replaced, so no Dev Server is needed.

Run:  pip install pytest httpx  &&  pytest -q
"""
import pytest
from fastapi.testclient import TestClient

import main


@pytest.fixture
def client(monkeypatch):
    sent = []

    async def fake_send(event, **kwargs):
        sent.append(event)
        return ["fake-event-id"]

    monkeypatch.setattr(main.inngest_client, "send", fake_send)
    main.reports.clear()
    c = TestClient(main.app)
    c.sent = sent
    return c


def test_health(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_post_report_returns_202_and_sends_one_event(client):
    res = client.post("/reports", json={"topic": "cats"})
    assert res.status_code == 202
    body = res.json()
    assert body["status"] == "pending" and body["id"]
    assert len(client.sent) == 1
    assert client.sent[0].name == "report/requested"
    assert client.sent[0].data == {"id": body["id"], "topic": "cats"}


@pytest.mark.parametrize("body", [{}, {"topic": ""}, {"topic": "   "}])
def test_missing_topic_is_400_and_creates_no_job(client, body):
    res = client.post("/reports", json=body)
    assert res.status_code == 400
    assert client.sent == [] and main.reports == {}


def test_status_endpoint(client):
    report_id = client.post("/reports", json={"topic": "cats"}).json()["id"]
    assert client.get(f"/reports/{report_id}").json()["status"] == "pending"
    assert client.get("/reports/nope").status_code == 404


def test_list_endpoint(client):
    client.post("/reports", json={"topic": "a"})
    client.post("/reports", json={"topic": "b"})
    assert [r["topic"] for r in client.get("/reports").json()] == ["a", "b"]

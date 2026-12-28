import json
import time

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from financial_agent import api, dialogue, observe
from financial_agent import history as h
from financial_agent import history_api as ui
from financial_agent.store import Store


def record(db, i, text="פייסל ₪100", **kwargs):
    with h.capture(
        db, dict(id=str(i), type="chat", incoming=i, question=text, **kwargs)
    ):
        observe.emit("intent.resolve", intent="web_research")
        h.note("google.search", inputs={"query": "public"})
        h.delivered("Hello", i + 100)
        observe.emit("worker.process", "recovered", duration_ms=120)


def test_private_grouping_and_erasure(tmp_path, monkeypatch, caplog):
    db = Store(tmp_path)
    record(db, 1, created=time.time() - 5000)
    record(db, 2)
    record(db, 3, reply=101)
    rows = h.visible(db)
    assert (
        len(rows) == 3
        and rows[0]["conversation"]
        == rows[2]["conversation"]
        != rows[1]["conversation"]
    )
    assert "פייסל" not in json.dumps(rows, ensure_ascii=False) + caplog.text
    result = ui.results(db, ui.Selection(conversation=rows[0]["conversation"]))
    assert result["items"][0]["parent"] == rows[2]["id"]
    assert result["items"][0]["question"] == "פייסל ₪100"
    assert result["items"][0]["answers"] == ["Hello"]
    assert (
        len(
            ui.results(
                db,
                ui.Selection(text="פייסל", outcome="recovered", tool="google.search"),
            )["items"]
        )
        == 3
    )
    h.erase(db, rows[0]["conversation"])
    assert len(h.visible(db)) == 1
    assert not db.size(h.blob(rows[0]["id"]))
    dialogue.control(db, "/memory off")
    record(db, 4)
    assert len(h.visible(db)) == 1
    dialogue.control(db, "/memory on")
    record(db, 5)
    assert len(h.visible(db)) == 2
    dialogue.control(db, "/forget all")
    dialogue.control(db, "/forget confirm")
    assert not h.visible(db) and not db.all("links")


def test_redacted_bounded_and_expired(tmp_path, monkeypatch):
    db = Store(tmp_path)
    record(db, 1, "password=do-not-save")
    i = h.visible(db)[0]
    assert b"do-not-save" not in db.file(h.blob(i["id"]))
    assert "4111" not in h.clean("4111 1111 1111 1111")
    assert h.bounded({"a": "x" * 65537})["truncated"]
    monkeypatch.setattr(h, "TTL", -1)
    assert not h.visible(db)
    h.expire(db)
    assert not db.all("history") and not db.size(h.blob(i["id"]))


def test_history_access_and_delete(tmp_path, monkeypatch):
    db = Store(tmp_path)
    app = FastAPI()
    app.include_router(ui.router(lambda: db), dependencies=[Depends(api.auth)])
    monkeypatch.setenv("LOCAL_PASSWORD", "synthetic")
    c = TestClient(app)
    path = "/conversations/privacy"
    assert c.get(path).status_code == 401
    c.auth = ("owner", "synthetic")
    assert c.post(path, json={"action": "pause"}).status_code == 403
    c.headers.update({"X-Finance": "1"})
    assert c.post(path, json={"action": "pause"}).json()["enabled"] is False
    record(db, 1)
    assert not h.visible(db)
    c.post(path, json={"action": "enable"})
    record(db, 2)
    assert c.post(path, json={"action": "delete", "confirm": True}).status_code == 422
    assert c.post(path, json={"action": "clear"}).status_code == 422
    assert c.post(path, json={"action": "clear", "confirm": True}).json()["turns"] == 0


def test_worker_history_and_isolation(tmp_path, monkeypatch):
    db = Store(tmp_path)
    event = {"type": "chat", "id": "a" * 32, "question": "/start", "status": "pending"}
    db.put("events/" + event["id"], event)
    api.process(db, event)
    api.process(db, event)
    rows = h.visible(db)
    assert len(rows) == 1 and rows[0]["outcome"] == "ok"
    assert h.read(db, rows[0])["answers"]
    monkeypatch.setattr(h, "save", lambda *_: 1 / 0)
    with h.capture(db, event):
        h.delivered("done")
    assert h.active.get() is None


def test_retry_and_privacy_fence(tmp_path):
    db = Store(tmp_path)
    event = dict(id="two", type="chat", question="test")
    with h.capture(db, event):
        observe.emit("worker.process", "retry")
    with h.capture(db, dict(event, attempts=2)):
        observe.emit("worker.process", "recovered")
    rows = h.visible(db)
    assert len(rows) == 1 and rows[0]["outcome"] == "recovered"
    assert {s["attempt"] for s in h.read(db, rows[0])["steps"]} == {1, 2}
    with h.capture(db, dict(event, id="other")):
        h.erase(db)
    assert not h.visible(db)


def test_no_raw_model_context(tmp_path):
    db = Store(tmp_path)
    with h.capture(db, dict(id="filter", type="chat", question="Hi")):
        h.model_request(
            "conversation",
            json.dumps({"question": "hi", "notes": ["HIDE_THIS"]}),
            600,
            False,
        )
        h.model_response(
            "conversation",
            json.dumps({"answer": "Hello", "reasoning": "HIDE_THIS"}),
            "stop",
        )
        h.model_response("web-research", "HIDE_THIS", "stop")
        h.delivered("Done")
    raw = db.file(h.blob(h.visible(db)[0]["id"]))
    assert b"HIDE_THIS" not in raw and b"Hello" in raw


def test_google_tool_and_delivery(tmp_path):
    db = Store(tmp_path)
    with h.capture(db, dict(id="search", type="chat", question="shows")):
        h.model_request("web-research", "shows", 2048, False)
        observe.emit("search.grounding", "ok", sources=2, attempt=1)
        h.tool_result(
            "financial-analysis",
            "summary",
            "private",
            time.monotonic(),
            dict(total=100, rows=["HIDDEN"]),
        )
        h.delivered("A verified answer")
    turn = h.read(db, h.visible(db)[0])
    steps = {step["stage"]: step["output"] for step in turn["steps"]}
    assert steps["google.search"]["sources"] == 2
    assert steps["telegram.output"]["text"] == "A verified answer"
    assert steps["tool.summary"] == {"returned": True, "total": 100}

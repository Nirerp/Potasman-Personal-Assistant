from fastapi import FastAPI
from fastapi.testclient import TestClient

from financial_agent import dashboard_files
from financial_agent.store import Store


def test_review_and_confirm(tmp_path, monkeypatch):
    db = Store(tmp_path)
    app = FastAPI()
    saved = []

    def upload(file, *args):
        saved.append(file.file.read())
        return {"id": "test"}

    app.include_router(dashboard_files.router(lambda: db, upload))
    c = TestClient(app)
    data = dict(provider="leumi", period="2026-01", control="12.00")
    raw = b"date,merchant,amount\n2026-01-02,Fuel,12"

    def send(path, content=raw):
        return c.post(
            "/v1/dashboard/" + path, files={"file": ("test.csv", content)}, data=data
        )

    r = send("preview").json()
    assert r["total"] == 1200 and not saved
    data["key"] = r["key"]
    assert send("confirm", raw + b"0").status_code == 409
    assert send("confirm").status_code == 200 and saved == [raw]
    db.put("previews/" + r["key"], {"expires": 1})
    assert send("confirm").status_code == 409
    assert send("preview", raw + b"0").status_code == 422
    ident = "a" * 32
    db.put("reports/" + ident, dict(start="2026-01-01", end="2026-01-02"))
    db.put("documents/" + ident, dict(kind="financial"))
    assert (
        c.get("/v1/dashboard/reports?month=2026-01").json()["reports"][0]["id"] == ident
    )
    db.put("events/" + ident, dict(type="chat", status="done"))
    assert c.get("/v1/dashboard/jobs/" + ident).status_code == 404

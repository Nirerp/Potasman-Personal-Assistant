from datetime import datetime, timezone

from fastapi.testclient import TestClient

from financial_agent import dashboard
from financial_agent.api import app


def test_dashboard_access(monkeypatch):
    monkeypatch.setenv("LOCAL_PASSWORD", "test")
    client = TestClient(app)
    assert client.get("/v1/dashboard/overview").status_code == 401
    client.auth = ("owner", "test")
    r = client.get("/v1/dashboard/overview")
    assert r.status_code == 200 and "no-store" in r.headers["cache-control"]
    assert r.json()["success"] is None
    assert client.get("/v1/dashboard/logs?hours=555").status_code == 422


def test_distinct_outcomes():
    end = datetime.now(timezone.utc).isoformat()
    rows = [
        dict(
            time=end,
            operation_id=ident,
            stage="worker.process",
            outcome=outcome,
            duration_ms=duration,
        )
        for ident, outcome, duration in [
            ("a", "ok", 200),
            ("a", "retry", 2),
            ("b", "review", 3),
        ]
    ]
    result = dashboard.overview(rows + [dict(stage="request", outcome="ok")], 24, end)
    assert (
        result["operations"] == 2 and result["success"] == 50 and result["p95"] == 200
    )
    assert sum(result["failures"]) == 1


def test_grouped_events_and_usage():
    row = dict(
        time="2026-01-01",
        stage="model.call",
        model="other",
        outcome="failed",
        duration_ms=4,
        trace="a",
    )
    rows = [row, row, dict(row, outcome="started")]
    assert dashboard.events("incidents", rows) == [
        dict(row, count=2, first_seen=row["time"])
    ]
    assert dashboard.events("traces", rows) == [row]
    assert dashboard.usage(rows, {})["models"] == {"other": 2}
    assert dashboard.usage([], {})["budget"] == 0


def test_trace_membership(monkeypatch):
    from contextlib import nullcontext

    monkeypatch.setenv("LOCAL_PASSWORD", "test")
    monkeypatch.setenv("PROJECT_ID", "test")
    monkeypatch.setattr(dashboard.access, "session", nullcontext)
    monkeypatch.setattr(dashboard.telemetry, "query", lambda *_: ([], False))
    client = TestClient(app)
    client.auth = ("owner", "test")
    path = "/v1/dashboard/traces/" + "b" * 32
    assert client.get(path).status_code == 404
    monkeypatch.setattr(
        dashboard.telemetry, "query", lambda *_: ([dict(trace="b" * 32)], False)
    )
    monkeypatch.setattr(
        dashboard.telemetry, "spans", lambda *_: [dict(span=2**60, parent=0)]
    )
    assert client.get(path).json()[0]["span"] == str(2**60)


def test_private_build(monkeypatch, tmp_path):
    from financial_agent import api

    monkeypatch.setenv("LOCAL_PASSWORD", "test")
    monkeypatch.setattr(api, "nexus", tmp_path)
    monkeypatch.delenv("TELEGRAM_TOKEN", raising=False)
    monkeypatch.delenv("PROJECT_ID", raising=False)
    (tmp_path / "index.html").write_text('<html data-runtime="unknown">Potasman</html>')
    assets = tmp_path / "nexus-assets"
    assets.mkdir()
    (assets / "app.js").write_text("example")
    c = TestClient(app)
    assert c.get("/nexus-assets/app.js").status_code == 401
    c.auth = ("owner", "test")
    response = c.get("/")
    assert (
        response.text == '<html data-runtime="sandbox">Potasman</html>'
        and "frame-ancestors 'none'" in response.headers["content-security-policy"]
    )
    for name in ("TELEGRAM_TOKEN", "PROJECT_ID"):
        monkeypatch.setenv(name, "configured")
        assert 'data-runtime="local"' in c.get("/").text
        monkeypatch.delenv(name)
    monkeypatch.setattr(api, "role", "portal")
    assert 'data-runtime="portal"' in c.get("/").text
    assert c.get("/nexus-assets/app.js").text == "example"
    assert c.get("/nexus-assets/app.js.map").status_code == 404


def test_degraded_and_recovered():
    end = datetime.now(timezone.utc).isoformat()
    rows = [
        dict(time=end, operation_id=i, stage="worker.process", outcome=result)
        for i, result in enumerate(["degraded", "recovered", "ok"], 1)
    ]
    s = dashboard.overview(rows, 24, end)
    assert s["success"] == 66.67 and sum(s["failures"]) == 1
    assert dashboard.events("incidents", rows)[0]["outcome"] == "degraded"


def test_search_counts_completed_grounded_attempts(tmp_path):
    from financial_agent.store import Store

    skills = [
        "research-search",
        "research-compare",
        "research-local",
        "merchant-research",
        "web-research",
        "conversation",
        "other",
    ]
    rows = [
        dict(stage="model.call", skill=s, duration_ms=15, outcome="ok") for s in skills
    ]
    rows.extend([dict(rows[0], stage="model.usage"), dict(rows[0], outcome="started")])
    assert dashboard.usage(rows, Store(tmp_path))["searches"] == 5

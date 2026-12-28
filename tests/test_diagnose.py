from datetime import datetime, timezone
from pathlib import Path

import pytest


@pytest.fixture
def cli(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1] / "scripts"))
    import diagnose

    return diagnose


def test_time(cli):
    now = datetime.now(timezone.utc)
    assert cli.window("2026-01-05 14:32", "", now)[0].hour == 12
    assert cli.window("2026-07-05 14:32", "", now)[0].hour == 11
    with pytest.raises(ValueError):
        cli.window("", "40d", now)


def test_redaction(cli):
    entry = cli.safe(
        {
            "timestamp": "2026-01-01T00:00:01Z",
            "jsonPayload": {
                "stage": "chat",
                "question": "secret",
                "operation_id": "secret",
                "error_code": "secret",
                "intent": "secret",
                "status": 200,
            },
        }
    )
    assert "secret" not in str(entry) and entry["stage"] == "chat"


def test_ambiguous(cli, monkeypatch):
    calls = []

    def lookup(session, f):
        calls.append(f)
        return (
            [
                {"route": "telegram", "operation_id": c * 32, "trace": c * 32}
                for c in "ab"
            ]
            if len(calls) > 1
            else []
        ), False

    monkeypatch.setattr(cli, "query", lookup)
    monkeypatch.setattr(cli, "spans", lambda *_: [])
    d = cli.diagnose(None, "diagnose", "2026-12-15 14:32", "30m", "")
    assert d["telegram_candidates"] == 2 and len(calls) == 3
    with pytest.raises(ValueError):
        cli.diagnose(None, "diagnose", "", "30m", "private")


def test_trace_sanitization(cli):
    class Session:
        def get(self, url, timeout):
            return self

        status_code = 200

        def raise_for_status(self):
            pass

        def json(self):
            return {
                "spans": [
                    {"name": "privatevalue"},
                    {
                        "name": "worker.process",
                        "spanId": "7",
                        "labels": {"payload": "privatevalue"},
                        "startTime": "2026-01-01T00:00:01Z",
                        "endTime": "2026-01-01T00:00:01.500Z",
                    },
                ]
            }

    result = cli.spans(Session(), "a" * 32)
    assert len(result) == 1 and result[0]["duration_ms"] == 500
    assert "privatevalue" not in str(result)


def test_no_raw_logs_or_injection(cli):
    class Session:
        def post(self, url, json, timeout):
            self.filter = json["filter"]
            return self

        def raise_for_status(self):
            pass

        def json(self):
            return {
                "entries": [
                    {
                        "timestamp": "2026-12-16T07:00:00Z",
                        "httpRequest": {"status": 503, "requestUrl": "privatevalue"},
                    }
                ]
            }

    session = Session()
    output = cli.diagnose(session, "errors", "", "1h", "")
    assert output["events"][0]["status"] == 503 and "privatevalue" not in str(output)
    assert "httpRequest.status>=500" in session.filter


def test_rejected_probe_does_not_hide_real_request(cli, monkeypatch):
    calls = []

    def lookup(session, f):
        calls.append(f)
        return [
            {
                "route": "telegram",
                "operation_id": "b" * 32,
                "outcome": "rejected",
                "status": 403,
            }
        ] if len(calls) == 1 else [
            {"route": "telegram", "operation_id": "a" * 32, "outcome": "ok"}
        ], False

    monkeypatch.setattr(cli, "query", lookup)
    result = cli.diagnose(None, "diagnose", "2026-12-15 14:32", "30m", "")
    assert len(calls) == 3 and result["telegram_candidates"] == 1
    assert result["events"][0]["operation_id"] == "a" * 32

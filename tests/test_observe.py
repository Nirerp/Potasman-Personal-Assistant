import json

import pytest

from financial_agent import observe as obs


def test_closed_schema(monkeypatch):
    rows = []
    monkeypatch.setattr(obs.logger, "log", lambda _, msg: rows.append(json.loads(msg)))
    with obs.scope():
        ident = obs.operation.get()
        obs.emit("request", question="secret", count=5, status="secret", code="secret")
        obs.emit("secret")
        with pytest.raises(ValueError), obs.stage("attachment"):
            raise ValueError("secret")
    assert not obs.operation.get()
    assert len(rows) == 2 and rows[0]["count"] == 5
    assert rows[1]["operation_id"] == ident and rows[1]["exception"] == "ValueError"
    assert "secret" not in str(rows)


def test_logging_failure(monkeypatch):
    def broken(*a):
        raise OSError

    monkeypatch.setattr(obs.logger, "log", broken)
    with obs.stage("request"):
        pass

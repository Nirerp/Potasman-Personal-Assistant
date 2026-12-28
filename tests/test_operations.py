import json
import sys
from types import SimpleNamespace

import httpx
import pytest

from financial_agent import agent, intelligence, observe, sheets
from financial_agent.store import Store


@pytest.fixture
def events(monkeypatch):
    entries = []
    monkeypatch.setattr(
        observe.logger, "log", lambda _, v: entries.append(json.loads(v))
    )
    yield entries
    assert "privatevalue" not in str(entries)


def test_delivery_failure(events, tmp_path, monkeypatch):
    monkeypatch.setenv("TELEGRAM_TOKEN", "privatevalue")
    monkeypatch.setenv("CHAT_ID", "privatevalue")
    monkeypatch.setattr(
        httpx,
        "post",
        lambda url, **kw: httpx.Response(429, request=httpx.Request("POST", url)),
    )
    with pytest.raises(httpx.HTTPStatusError):
        agent.deliver(Store(tmp_path), "privatevalue", "privatevalue")
    assert (
        events[-1]["error_code"] == "TELEGRAM_RATE_LIMITED"
        and events[-1]["status"] == 429
    )


def test_model_fallback(events, tmp_path, monkeypatch):
    db = Store(tmp_path)
    monkeypatch.setenv("AI_ENABLED", "1")
    monkeypatch.setenv("PROJECT_ID", "privatevalue")

    def fail(**kw):
        raise TimeoutError("privatevalue")

    monkeypatch.setitem(sys.modules, "litellm", SimpleNamespace(completion=fail))
    assert intelligence.ask(db, "conversation", "privatevalue") == {}
    assert any(e.get("error_code") == "MODEL_TIMEOUT" for e in events)
    assert any(e["stage"] == "model.setup" and e["outcome"] == "ok" for e in events)
    fake = sys.modules["litellm"]
    fake.completion = lambda **kw: SimpleNamespace(
        _hidden_params={},
        choices=[SimpleNamespace(message=SimpleNamespace(content="privatevalue"))],
    )
    assert intelligence.ask(db, "conversation", "privatevalue") == {}
    assert any(e.get("error_code") == "MODEL_INVALID_RESPONSE" for e in events)


def test_parse_metadata(events):
    sheets.read(b"Team,Value\nprivatevalue,2", "csv")
    assert events[-1]["rows"] == 1 and events[-1]["sheets"] == 1


def test_budget_crossing_and_exhaustion(events, tmp_path, monkeypatch):
    db = Store(tmp_path)
    monkeypatch.setenv("AI_ENABLED", "1")
    monkeypatch.setenv("PROJECT_ID", "privatevalue")
    fake = SimpleNamespace(
        completion=lambda **kw: SimpleNamespace(
            _hidden_params={},
            choices=[SimpleNamespace(message=SimpleNamespace(content="{}"))],
        )
    )
    monkeypatch.setitem(sys.modules, "litellm", fake)
    key = "usage/" + str(intelligence.now().date())[:7]
    for calls in [319, 399, 400]:
        db.put(key, dict(calls=calls, search=0, usd=0.0))
        intelligence.ask(db, "conversation", "privatevalue")
    assert [e["budget_percent"] for e in events if "budget_percent" in e] == [80, 100]
    assert events[-1]["error_code"] == "MODEL_BUDGET_EXHAUSTED"

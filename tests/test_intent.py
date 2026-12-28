import pytest

from financial_agent import intelligence
from financial_agent.intent import ConversationContext, FileReference, Intent, classify


@pytest.mark.parametrize(
    "q,expected",
    [
        ("hey, what can you help me out with today?", Intent.HELP),
        ("מה אתה יודע לעשות?", Intent.HELP),
        ("what is the weather today?", Intent.SEARCH),
        ("my expenses", Intent.FINANCE),
        ("hello", Intent.CHAT),
        ("make a PDF", Intent.PDF),
        ("draw a graph", Intent.CHART),
        ("please analyze this for me", Intent.CLARIFY),
    ],
)
def test_route(q, expected):
    assert classify(None, q).intent == expected


def test_private_ambiguity(monkeypatch):
    ctx = ConversationContext(FileReference("secret", "xlsx", 1, 99), direct=True)
    calls = []

    def model(db, role, value):
        calls.append(value)
        return {"intent": "prepare_import"}

    monkeypatch.setattr(intelligence, "ask", model)
    assert classify(None, "walk me through it", ctx).intent == Intent.CLARIFY
    assert classify(None, "123456789", ctx).intent == Intent.CLARIFY
    assert calls == ["walk me through it"]
    assert classify(None, "please analyze this for me", ctx).intent == Intent.ANALYZE
    assert classify(None, "תנתח לי את זה", ctx).intent == Intent.ANALYZE
    assert classify(None, "don't analyze this", ctx).intent == Intent.CLARIFY
    assert classify(None, "save these transactions", ctx).intent == Intent.IMPORT
    assert classify(None, "/report", ctx).intent == Intent.CHAT

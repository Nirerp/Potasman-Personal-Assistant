import sys
from types import SimpleNamespace

from financial_agent import dialogue as d
from financial_agent import web
from financial_agent.store import Store


def test_public(tmp_path, monkeypatch):
    db = Store(tmp_path)
    calls = []

    def completion(**kw):
        calls.append(kw)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="Show <script>"))],
            _hidden_params=dict(
                vertex_ai_grounding_metadata=[
                    dict(
                        groundingChunks=[
                            {"web": {"uri": "https://example.com"}},
                            {"web": {"uri": "http://ignore"}},
                        ],
                        groundingSupports=[dict(groundingChunkIndices=[0, 1, 2])],
                        searchEntryPoint=dict(
                            renderedContent="<strong>Suggestions</strong>"
                        ),
                        webSearchQueries=["Kfar Saba", "shows"],
                    )
                ]
            ),
        )

    monkeypatch.setitem(sys.modules, "litellm", SimpleNamespace(completion=completion))
    monkeypatch.setenv("AI_ENABLED", "1")
    monkeypatch.setenv("PROJECT_ID", "synthetic")
    e = dict(id="a" * 32, question="Who has shows coming up in Kfar Saba?")
    d.control(db, "/remember I prefer Jazz")
    result = d.converse(db, e)
    assert "example.com" in result and "ignore" not in result
    assert "Jazz" not in str(calls)
    assert db.all("usage")[0]["queries"] == 2
    assert not d.recent(db)
    assert not web.evidence([], "missing")
    assert "public" in web.research(db, e, "my address today")
    monkeypatch.setenv("SEARCH_SUGGESTIONS_REQUIRED", "1")
    assert web.research(db, e, "what about tomorrow") == web.UNVERIFIED
    assert "Kfar Saba" in str(calls[-1])
    monkeypatch.setenv("PORTAL_URL", "https://example.com")
    assert "private" in web.research(db, e, "מי מופיע השבוע")
    assert e["buttons"][0][0]["url"].endswith(e["id"])
    view = db.all("views")[0]
    page = web.page(view)
    assert "<strong>" in page and "<script>" not in page
    db.put("views/" + e["id"], dict(view, expires=0))
    d.clean(db)
    assert not db.all("views")


def test_research_recovery(tmp_path, monkeypatch):
    db = Store(tmp_path)
    calls = []

    def complete(**kw):
        calls.append(kw)
        return SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(
                        content=None if len(calls) == 1 else "הצגה"
                    ),
                    finish_reason="stop",
                )
            ],
            _hidden_params={
                "vertex_ai_grounding_metadata": {
                    "groundingSupports": [{"groundingChunkIndices": [0]}],
                    "groundingChunks": [{"web": {"uri": "https://example.org"}}],
                }
            },
        )

    monkeypatch.setitem(sys.modules, "litellm", SimpleNamespace(completion=complete))
    monkeypatch.setenv("AI_ENABLED", "1")
    monkeypatch.setenv("PROJECT_ID", "synthetic")
    q = "הצגות ילדים בכפר סבא"
    assert "https://example.org" in web.research(db, {}, q)
    assert len(calls) == 2 and calls[0]["max_tokens"] == 2048
    assert calls[0]["messages"] != calls[1]["messages"]
    assert db.all("usage")[0]["search"] == 2
    assert web.evidence([], None, diagnostic=True)["failure"] == "SEARCH_EMPTY_RESPONSE"
    assert (
        web.evidence([], "text", diagnostic=True)["failure"]
        == "SEARCH_MISSING_METADATA"
    )
    assert (
        web.evidence([], "text", diagnostic=True, finish="length")["failure"]
        == "SEARCH_TRUNCATED"
    )
    assert web.evidence([{}], "text", diagnostic=True)["failure"] == "SEARCH_NO_SOURCES"
    assert (
        web.evidence(
            [complete()._hidden_params["vertex_ai_grounding_metadata"]],
            "https://fake.test",
            diagnostic=True,
        )["failure"]
        == "SEARCH_INVALID_CITATIONS"
    )


def test_research_budget_and_exhaustion(tmp_path, monkeypatch):
    db = Store(tmp_path)
    attempts = []

    def ask(*args, **kwargs):
        attempts.append(kwargs)
        return {"failure": "SEARCH_NO_SOURCES"}

    monkeypatch.setattr(web.intelligence, "ask", ask)
    assert "לא הצלחתי" in web.research(db, {}, "הצגות ילדים")
    assert attempts == [{}, {"retry": True}]
    monkeypatch.setattr(
        web.intelligence, "ask", lambda *a: {"failure": "MODEL_BUDGET_EXHAUSTED"}
    )
    assert "limit" in web.research(db, {}, "shows")


def test_retry_outcome(tmp_path, monkeypatch):
    from financial_agent import observe

    db = Store(tmp_path)
    responses = iter([{}, dict(answer="Show", sources=["https://example.org"]), {}, {}])
    monkeypatch.setattr(web.intelligence, "ask", lambda *a, **kw: next(responses))
    state = {}
    tok = observe.result.set(state)
    try:
        web.research(db, {}, "shows")
        assert state["outcome"] == "recovered"
        web.research(db, {}, "shows")
        assert state["outcome"] == "degraded"
    finally:
        observe.result.reset(tok)

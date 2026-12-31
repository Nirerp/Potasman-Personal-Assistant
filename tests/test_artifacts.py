import pytest

from financial_agent.artifacts import ArtifactRequest, chart_type, parse_rows, pdf, plot


@pytest.mark.parametrize(
    "kind", ["bar", "line", "stacked", "grouped", "scatter", "donut"]
)
def test_plot(kind):
    rows = parse_rows("ינואר: 10\nFebruary: 20")
    assert chart_type("", rows) == "line"
    assert chart_type(kind + " chart", rows) == kind
    if kind in ("stacked", "grouped", "scatter"):
        rows = parse_rows("א 10,20; ב 20,30")
        assert chart_type("", rows) == "grouped"
    req = ArtifactRequest(
        "מבחן · Test", "<img src=file:///etc/passwd>", rows, kind, True
    )
    data = plot(req)
    assert data.startswith(b"\x89PNG")
    if kind == "bar":
        assert pdf(req, data).startswith(b"%PDF")
        assert pdf(ArtifactRequest("שלום")).startswith(b"%PDF")


def test_validate():
    for text in ("a: 1", "b: 1;b: 3", "a: 1, 2;b: 3", "a: nan;b: 2"):
        with pytest.raises(ValueError):
            parse_rows(text)
    rows = parse_rows("a -10, b 2")
    assert chart_type("", rows) == "bar"
    with pytest.raises(ValueError):
        plot(ArtifactRequest("x", rows=rows, kind="donut"))
    with pytest.raises(ValueError):
        plot(ArtifactRequest("x"))


def test_build(tmp_path, monkeypatch):
    from financial_agent import artifacts as a
    from financial_agent.store import Store

    db = Store(tmp_path)
    calls = []

    def ask(db, role, value):
        calls.append(value)
        return {"title": "A test", "body": "A report"}

    monkeypatch.setattr(a.intelligence, "ask", ask)
    assert a.build(db, "bar chart\nprivate 200\nsecret 300")[1]
    assert a.build(db, "change that to a line chart")[0].kind == "line"
    assert a.build(db, "make a PDF of that")[2]
    assert a.build(db, "chart: A 1, B 2")[1]
    assert a.build(db, "PDF\nprivate stuff")[2]
    assert not calls
    assert a.build(db, "PDF about dolphins")[2]
    assert calls == ["PDF about dolphins"]
    with pytest.raises(ValueError):
        a.build(db, "graph")
    assert a.parse_rows("A: 1\nB: -2.25") == [["A", 1], ["B", -2.25]]


@pytest.mark.parametrize(
    "question", ["Create a PDF\nSimple example", "צור מסמך PDF\nדוגמה בעברית"]
)
def test_pasted_text_pdf_skips_graph_and_model(tmp_path, monkeypatch, question):
    import sys

    from financial_agent import agent, intelligence, runtime
    from financial_agent.store import Store

    db = Store(tmp_path)
    monkeypatch.setitem(sys.modules, "langgraph.graph", None)
    monkeypatch.delenv("TELEGRAM_TOKEN", raising=False)
    monkeypatch.setattr(
        intelligence, "ask", lambda *a, **kw: pytest.fail("unexpected model call")
    )
    original_all = db.all

    def read(table):
        assert table != "memories"
        return original_all(table)

    monkeypatch.setattr(db, "all", read)
    before = runtime.current.get()
    event = dict(type="chat", id="a" * 32, question=question)
    agent.run(db, event)
    doc = db.get("documents/" + event["id"])
    assert db.file(doc["path"]).startswith(b"%PDF")
    assert runtime.current.get() is before
    agent.run(db, event)
    assert len(db.all("documents")) == 1


@pytest.mark.parametrize("term", ["pieces", "copies", "pieces sold"])
def test_pie_requires_a_word(term):
    rows = [["A", 1], ["B", 2]]
    assert chart_type(term, rows) == "bar"
    for word in ("pie chart", "donut", "עוגה"):
        assert chart_type(word, rows) == "donut"

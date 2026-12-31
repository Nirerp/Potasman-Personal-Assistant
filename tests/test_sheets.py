import pytest

from financial_agent import agent, attachments, sheets
from financial_agent.store import Store, key

DATA = b"Date,Product,Sales\n2026-01-01,Apple,3\n2026-02-01,Pear,4\n2026-05-01,Pear,6\n"


def test_queries():
    table = sheets.read(DATA, "csv")[0]

    def ask(q):
        return sheets.analyse(table, q, False)

    assert "mean 4.3333" in ask("average of column C".lower()).body
    assert ask("top 10 products").rows[0] == ["Pear", 10]
    assert ask("compare first two quarters").rows == [["2026 Q1", 7], ["2026 Q2", 6]]
    assert "sum 10" in ask("filter product = pear").body
    assert "sum 6" in ask("filter sales > 5").body
    assert ask("highest sales").rows == [["2026-05-01", 6]]
    assert not sheets.read(b"date,merchant\n2025-01-01,x", "csv")
    assert not sheets.read(b"x", "pdf")
    for q in (
        "average of column Z",
        "filter x",
        "filter sales < 1",
        "group by nonexistent",
    ):
        with pytest.raises(sheets.Clarify):
            ask(q.lower())
    with pytest.raises(sheets.Clarify):
        sheets.choose([table, table], "")
    assert sheets.choose([table, table], "sheet 2") == table
    with pytest.raises(sheets.Clarify):
        sheets.read(b"", "csv")
    cat = sheets.read(b"color,city\nred,x\nred,x\nblue,", "csv")[0]
    assert "Missing cells 1" in sheets.analyse(cat, "", False).body
    assert sheets.analyse(cat, "", True).rows[0] == ["red", 2]
    with pytest.raises(sheets.Clarify):
        sheets.analyse(cat, "average", False)


def test_sheet_flow(tmp_path, monkeypatch):
    db = Store(tmp_path)
    calls = []
    messages = []
    monkeypatch.delenv("TELEGRAM_TOKEN", raising=False)
    monkeypatch.setattr(
        attachments, "download", lambda ident: calls.append(ident) or DATA
    )
    monkeypatch.setattr(
        agent, "deliver", lambda db, i, text, *args, **kw: messages.append(text)
    )
    agent.run(
        db,
        attachments.attachment_event(
            "a",
            dict(file_name="x.csv", file_id="f", file_size=123),
            "Please analyze this",
        ),
    )
    assert "sum 13" in messages[-1]
    for q in ["top 10 products", "make that a PDF"]:
        agent.run(db, dict(type="chat", question=q, id=key(q)))
    assert calls == ["f"] * 3
    assert "Pear · 10" in messages[-2]
    assert db.all("documents") and not db.all("transactions")


def test_monthly():
    table = sheets.read(
        b"Date,Sales\n2026-01-02,8\n2026-01-10,4\n2026-02-01,11", "csv"
    )[0]
    assert sheets.analyse(table, "which month had highest sales?", False).rows == [
        ["2026-01", 12]
    ]


@pytest.mark.parametrize(
    "header,question,expected",
    [
        ("Corporate sales", "generate a chart of sales by region", 8),
        ("Sales", "generate a chart of sales by region", 8),
        ("Sales", "average sales by region", 4),
        ("Sales", "ממוצע לפי region", 4),
        ("interest_rate", "chart by region", 4),
    ],
)
def test_grouping_words(header, question, expected):
    result = sheets.analyse(
        sheets.Sheet("Data", ["Region", header], [("A", "2"), ("A", "6"), ("B", "1")]),
        question,
        False,
    )
    assert ["A", expected] in result.rows
    if header == "Corporate sales":
        assert "sum 9" in result.body

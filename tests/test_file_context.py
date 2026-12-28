from financial_agent import agent, attachments, dialogue, file_context
from financial_agent.store import Store, key


def test_context(tmp_path, monkeypatch):
    db = Store(tmp_path)
    calls = []
    sent = []
    monkeypatch.setattr(
        agent, "deliver", lambda db, i, text, *a, **kw: sent.append(text)
    )
    monkeypatch.setattr(
        attachments,
        "download",
        lambda f: (
            calls.append(f)
            or b"date,merchant,amount\n2026-01-20,Fuel,12\n2026-01-20,Netflix,5"
        ),
    )

    def upload(doc, q=""):
        event = attachments.attachment_event(
            key(doc, q), {"file_name": "safe.csv", "file_id": doc, "file_size": 500}, q
        )
        agent.run(db, event)

    def ask(q):
        agent.run(db, dict(type="chat", id=key(q), question=q))

    upload("one")
    assert not calls
    ask("please analyze this")
    assert calls == ["one"] and "17.00" in sent[-1]
    ask("How much did I spend on fuel?")
    assert "12.00" in sent[-1] and "17.00" not in sent[-1]
    upload("two")
    ask("what are the findings?")
    assert "Which file" in sent[-1]
    upload("two", "תנתח את הקובץ")
    assert calls[-1] == "two"
    ask("make that a PDF")
    assert len(db.all("documents")) == 1
    assert not db.all("transactions") and not db.all("statements")
    dialogue.control(db, "/memory off")
    upload("x", "please analyze this")
    assert calls[-1] == "x" and not file_context.references(db)
    ask("please analyze this")
    assert "Which file" in sent[-1]
    dialogue.control(db, "/memory on")
    upload("y")
    monkeypatch.setattr(file_context.time, "time", lambda: 9999999999)
    dialogue.clean(db)
    assert not file_context.references(db)

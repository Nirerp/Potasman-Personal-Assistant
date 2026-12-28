import pytest

from financial_agent import agent, attachments, imports
from financial_agent.store import Store, key


@pytest.fixture
def fixture(tmp_path, monkeypatch):
    db = Store(tmp_path)
    data = [b"date,merchant,amount\n2026-01-01,Fuel,42\n"]
    messages = []
    monkeypatch.delenv("TELEGRAM_TOKEN", raising=False)
    monkeypatch.delenv("AI_ENABLED", raising=False)
    monkeypatch.setattr(attachments, "download", lambda f: data[0])
    monkeypatch.setattr(
        agent,
        "deliver",
        lambda db, i, text, *args, **kw: messages.append((text, kw.get("buttons"))),
    )

    def send(q, doc=False):
        e = (
            attachments.attachment_event(
                key(q),
                dict(file_id="test", file_name="test.csv", file_size=100),
                q,
                123,
            )
            if doc
            else dict(id=key(q), type="chat", question=q)
        )
        agent.run(db, e)
        return messages[-1]

    return db, send, data


def test_confirm(fixture):
    db, send, data = fixture
    assert "provider" in send("save these transactions", True)[0]
    text, buttons = send("Isracard 2026-01")
    assert "42.00" in text and "#123" in text
    assert not db.all("transactions")
    send("yes")
    assert not db.all("transactions")
    command = buttons[0][0]["callback_data"]
    send(command)
    send(command)
    assert len(db.all("transactions")) == 1
    assert len(db.all("statements")) == 1 and not db.all("statements")[0]["verified"]
    assert not db.get(imports.PATH)
    assert "already" in send("import Isracard 2026-01", True)[0]


def test_invalid(fixture):
    db, send, data = fixture
    q = "שמור את זה לאומי 2026-01"
    _, buttons = send(q, True)
    assert "Cancelled" in send(buttons[0][1]["callback_data"])[0]
    command = buttons[0][0]["callback_data"]
    assert "Expired" in send(command)[0]
    send(q, True)
    db.put(imports.PATH, dict(db.get(imports.PATH), expires=1))
    assert "Expired" in send(command)[0]
    send(q, True)
    data[0] += b"2026-01-02,Test,1\n"
    assert "No import" in send(command)[0]
    data[0] += b",NoDate,2\n"
    assert "No import" in send(q, True)[0]
    assert "No import" in send("save file leumi 2099-11", True)[0]
    assert not db.all("transactions")
    assert not imports.details("leumi Isracard 2026-01")
    assert not imports.details("Isracard 2026-01-12")


def test_months():
    assert imports.details("Isracard March 2025") == ("isracard", "2025-03")
    assert imports.details("דף בנק לאומי מאפריל 2025") == ("leumi", "2025-04")
    assert imports.details("Isracard April 2025 or March 2025") is None

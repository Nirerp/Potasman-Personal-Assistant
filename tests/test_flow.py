import pytest
from fastapi.testclient import TestClient

from financial_agent.api import app, store
from financial_agent.intelligence import safe
from financial_agent.ledger import active
from financial_agent.statements import parse
from financial_agent.store import Store, now


@pytest.fixture
def context(tmp_path, monkeypatch):
    for k in ("PROJECT_ID", "TELEGRAM_TOKEN", "AI_ENABLED"):
        monkeypatch.delenv(k, raising=False)
    for k, v in dict(
        LOCAL_PASSWORD="private",
        DEVICE_AUTH="Bearer test",
        TELEGRAM_SECRET="secret",
        CHAT_ID="42",
    ).items():
        monkeypatch.setenv(k, v)
    monkeypatch.chdir(tmp_path)
    store.cache_clear()
    client = TestClient(
        app, headers={"x-finance": "1", "Authorization": "Basic b3duZXI6cHJpdmF0ZQ=="}
    )
    yield client, store()
    store.cache_clear()


def buy(client):
    event = dict(
        event_id="purchase01",
        merchant="עסק חדש",
        amount_minor=120000,
        occurred_at=now().isoformat(),
        currency="ILS",
        card_alias="personal-mastercard",
    )
    assert client.post("/v1/events/apple-pay", json=event).status_code == 403
    for _ in range(2):
        r = client.post(
            "/v1/events/apple-pay", json=event, headers={"Authorization": "Bearer test"}
        )
        assert r.json()["status"] == "done"


def test_full_flow(context):
    c, db = context
    buy(c)
    assert len(active(db)) == 1
    code = active(db)[0]["id"][:10]

    def send(text, num):
        return c.post(
            "/v1/webhooks/telegram",
            headers={"X-Telegram-Bot-Api-Secret-Token": "secret"},
            json={
                "update_id": num,
                "message": {
                    "text": text,
                    "chat": {"id": 42, "type": "private"},
                    "from": {"id": 42},
                },
            },
        ).json()["id"]

    send(code + " דלק תמיד", 1)
    assert active(db)[0]["category"] == "fuel"
    first = send("give me a report about my expenses up till now", 2)
    assert db.get("reports/" + first)["total"] == 120000
    assert c.get("/v1/reports/" + first).content.startswith(b"%PDF")
    assert c.get("/v1/reports/" + first + "?format=png").content.startswith(b"\x89PNG")
    day = str(now().date())
    for provider, csv in [
        (
            "isracard",
            f"תאריך עסקה,שם בית עסק,סכום עסקה,סכום לחיוב,תשלומים\n{day},עסק חדש,1200,100,1/12",
        ),
        ("leumi", f"תאריך,תיאור,חובה,זכות\n{day},ישראכרט,100,"),
    ]:
        response = c.post(
            "/v1/statements",
            data=dict(provider=provider, period=day[:7], total=10000),
            files={"file": ("test.csv", csv.encode())},
        )
        assert response.json()["status"] == "done"
    final = db.get("reports/" + response.json()["id"])
    assert (
        final["total"] == 10000 and final["remaining"] == 110000 and final["complete"]
    )
    assert final["amounts"] == {"fuel": 10000}
    assert Store().get("reports/" + first)["total"] == 120000


def test_security(context):
    c, db = context
    assert TestClient(app).get("/v1/sync-status").status_code == 401
    assert c.post("/v1/webhooks/telegram", json={}).status_code == 403
    assert "123456789" not in safe("123456789")
    with pytest.raises(ValueError):
        parse(b"wrong,fields\n1,2", "csv", "isracard", "2026-10", "card")


def test_replay_and_refund(context):
    from datetime import date

    from financial_agent.ledger import summary
    from financial_agent.statements import reconcile

    _, db = context
    rows = parse(
        b"date,merchant,amount\n2026-01-11,Fuel,10\n2026-01-11,Fuel,10\n2026-01-12,Fuel,-5",
        "csv",
        "isracard",
        "2026-01",
        "a",
    )
    with pytest.raises(ValueError):
        reconcile(db, rows, "isracard", "2026-01", "a", 1600)
    assert not active(db)
    for _ in range(2):
        reconcile(db, rows, "isracard", "2026-01", "a", 1500)
    assert len(active(db)) == 3
    assert summary(db, date(2026, 1, 1), date(2026, 1, 31))["total"] == 1500


def test_xlsx_and_goals(context):
    import io

    import openpyxl

    from financial_agent.agent import chat, goals

    c, db = context
    b = openpyxl.Workbook()
    b.active.append(["date", "merchant", "amount"])
    b.active.append([now().date(), "פייסל", 12.30])
    f = io.BytesIO()
    b.save(f)
    assert (
        parse(f.getvalue(), "xlsx", "isracard", str(now())[:7], "a")[0]["amount"]
        == 1230
    )
    buy(c)
    r = active(db)[0]
    chat(db, {"id": "reply", "question": r["id"][:10] + " fuel"})
    chat(db, {"id": "goal", "question": "/budget fuel 1500"})
    goals(db)
    goals(db)
    alerts = [m for m in db.all("messages") if m["id"].endswith("-fuel-80")]
    assert len(alerts) == 1


def test_ambiguous_notification_is_not_silently_merged(context):
    from financial_agent.ledger import ingest

    _, db = context
    data = dict(
        merchant="Test",
        date="2026-03-01",
        billing="2026-03-01",
        currency="ILS",
        amount=100,
        card_alias="a",
        time=100,
    )
    for i in range(2):
        ingest(db, dict(data, id=str(i), source="apple-pay"))
    assert ingest(db, dict(data, id="third", source="isracard"))["state"] == "review"


def test_search_privacy(context, monkeypatch):
    from financial_agent import intelligence

    _, db = context
    calls = []
    monkeypatch.setattr(intelligence, "ask", lambda *args: calls.append(args))
    for name in (
        "bit transfer",
        "העברה",
        "123456789",
        "someone@example.com",
        "private name",
    ):
        intelligence.suggest(db, {"name": name, "amount": 32500})
    assert not calls


def test_search_sends_only_approved_public_name(context, monkeypatch):
    from financial_agent import intelligence

    _, db = context
    calls = []

    def search(store, role, value):
        calls.append((role, value))
        return {"category": "groceries", "sources": ["https://example.org"]}

    monkeypatch.setattr(intelligence, "ask", search)
    row = {"name": "שופרסל", "amount": 4224, "card_alias": "private"}
    intelligence.suggest(db, row, approved=True)
    intelligence.suggest(db, row, approved=True)
    assert row["suggestion"] == "groceries"
    assert calls == [("research", "שופרסל")]


def test_wrong_telegram_user_and_missing_csrf(context):
    c, db = context
    assert c.post("/v1/reports", headers={"x-finance": ""}, json={}).status_code == 403
    response = c.post(
        "/v1/webhooks/telegram",
        headers={"X-Telegram-Bot-Api-Secret-Token": "secret"},
        json={
            "update_id": 5,
            "message": {
                "chat": {"type": "private", "id": 42},
                "from": {"id": 43},
                "text": "/report",
            },
        },
    )
    assert response.status_code == 403
    assert db.all("events") == []


def test_telegram_document_preview_and_import(context, monkeypatch):
    import io

    import openpyxl

    from financial_agent import attachments

    c, db = context
    book = openpyxl.Workbook()
    book.active.append(["date", "merchant", "amount"])
    book.active.append(["2026-01-04", "Fuel", 50])
    f = io.BytesIO()
    book.save(f)
    calls = []

    def download(file_id):
        calls.append(file_id)
        return f.getvalue() if file_id == "test" else b"invalid"

    monkeypatch.setattr(attachments, "download", download)
    doc = dict(file_id="test", file_name="test.xlsx", file_size=len(f.getvalue()))

    def send(n, user=42, **kw):
        return c.post(
            "/v1/webhooks/telegram",
            headers={"X-Telegram-Bot-Api-Secret-Token": "secret"},
            json={
                "update_id": n,
                "message": {
                    "chat": {"id": user, "type": "private"},
                    "from": {"id": user},
                    **kw,
                },
            },
        )

    assert send(1, 43, document=doc).status_code == 403
    assert send(2, document=doc, caption="findings?").json()["status"] == "done"
    assert any("Fuel · ₪50.00" in m["text"] for m in db.all("messages"))
    assert calls == ["test"] and not active(db)
    calls.clear()
    send(3, document=dict(doc, file_size=10000001), caption="/import leumi 2026-01")
    assert not calls
    for _ in range(2):
        assert (
            send(
                4, text="/analyze isracard 2026-01", reply_to_message={"document": doc}
            ).json()["status"]
            == "done"
        )
    assert calls == ["test"]
    assert not active(db) and not db.all("statements")
    assert any("Fuel · ₪50.00" in m["text"] for m in db.all("messages"))
    result = send(7, text="/analyze", reply_to_message={"document": doc})
    assert result.json()["status"] == "done"
    preview = next(m for m in db.all("messages") if m["id"] == result.json()["id"])
    assert "Fuel · ₪50.00" in preview["text"] and "2026-01-04" in preview["text"]
    assert not active(db) and not db.all("statements")
    send(8, text="/import", reply_to_message={"document": doc})
    assert calls == ["test", "test"] and not active(db)
    send(5, document=dict(doc, file_id="broken"), caption="/import leumi 2026-01")
    assert any("לא הצלחתי" in m["text"] for m in db.all("messages"))
    assert not active(db)
    assert (
        send(6, document=doc, caption="/import isracard 2026-01").json()["status"]
        == "done"
    )
    assert len(active(db)) == 1 and active(db)[0]["amount"] == 5000


def test_download_validates_telegram_path_and_stream(monkeypatch):
    import httpx

    from financial_agent import attachments

    monkeypatch.setenv("TELEGRAM_TOKEN", "fake")
    path = "documents/file_1.xlsx"

    def serve(request):
        if request.method == "POST":
            assert request.url.path == "/botfake/getFile"
            return httpx.Response(200, json={"result": {"file_path": path}})
        assert request.url.path == "/file/botfake/documents/file_1.xlsx"
        return httpx.Response(200, content=b"example")

    client = httpx.Client
    monkeypatch.setattr(
        httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(serve), **kw)
    )
    assert attachments.download("test") == b"example"
    monkeypatch.setattr(attachments, "LIMIT", 3)
    with pytest.raises(ValueError):
        attachments.download("test")
    path = "../unsafe"
    with pytest.raises(ValueError):
        attachments.download("test")


def make_excel(rows):
    import io

    import openpyxl

    book = openpyxl.Workbook()
    for row in rows:
        book.active.append(row)
    data = io.BytesIO()
    book.save(data)
    return data.getvalue()


def test_hebrew_excel_sections():
    header = [
        "\u200fתאריך רכישה",
        "שם העסק",
        "סכום העסקה",
        'סכום החיוב בש"ח',
        "מטבע החיוב",
    ]
    data = make_excel(
        [
            ["פירוט עסקאות"],
            [],
            header,
            ["01.10.26", "Test", 1200, 100, "ש״ח"],
            ['סה"כ חיובים', None, None, 100],
            header,
            ["02/10/2026 14:20", "Test", 20, "(20.00)", "₪"],
            [None, "סך הכל", None, 80],
        ]
    )
    rows = parse(data, "xlsx", "preview", None, "test")
    assert [r["amount"] for r in rows] == [10000, -2000]
    assert rows[0]["original"] == 120000
    assert all(r["currency"] == "ILS" for r in rows)


def test_excel_bank_headers_and_errors():
    from financial_agent.statements import StatementError

    header = ["תאריך הפעולה", "תאור הפעולה", "חובה בש״ח", "זכות בש״ח"]
    rows = [
        header,
        ["01/11/2026", "Test", 100, None],
        ["02/11/2026", "Test", None, 200],
    ]
    result = parse(make_excel(rows), "xlsx", "preview", None, "test")
    assert [(r["kind"], r["amount"]) for r in result] == [
        ("expense", 10000),
        ("income", -20000),
    ]
    with pytest.raises(StatementError, match="שורה 4") as exc:
        parse(
            make_excel(rows + [["03/11/2026", "Sensitive", "bad", None]]),
            "xlsx",
            "preview",
            None,
            "test",
        )
    assert "Sensitive" not in str(exc.value)
    with pytest.raises(StatementError, match="כותרות"):
        parse(make_excel([["not a statement"]]), "xlsx", "preview", None, "test")


def test_preview_incomplete_rows(context, monkeypatch):
    from financial_agent import agent, attachments
    from financial_agent.statements import StatementError

    _, db = context
    workbook = make_excel(
        [["date", "merchant", "amount", "billing"]]
        + [["2026-11-01", "Test", 1]] * 30
        + [
            [None, "Skipped", 999],
            [None, "Billing", 10, "2026-11-04"],
            ["2026-11-05", "No amount", None],
            ["2026-11-06", "After", 20],
        ]
    )
    monkeypatch.setattr(attachments, "download", lambda _: workbook)
    messages = []
    monkeypatch.setattr(
        agent,
        "deliver",
        lambda db, ident, text, image=None: messages.append((text, image)),
    )
    event = attachments.attachment_event(
        "preview",
        dict(file_name="sample.xlsx", file_id="x", file_size=len(workbook)),
        "/analyze",
    )
    agent.run(db, event)
    result, chart = messages[-1]
    assert chart.startswith(b"\x89PNG")
    assert "₪60.00" in result and "After" in result and "Skipped" not in result
    assert "לא נכללה · טבלה 1, שורה 32" in result
    assert "נכללה · טבלה 1, שורה 33" in result
    assert "שורה 34" in result and not active(db)
    with pytest.raises(StatementError, match="שורה 32"):
        parse(workbook, "xlsx", "isracard", "2026-11", "test")


def test_preview_without_any_valid_rows(context, monkeypatch):
    from financial_agent import agent, attachments

    _, db = context
    data = b"date,merchant,amount\n,Test,100\n"
    monkeypatch.setattr(attachments, "download", lambda _: data)
    event = attachments.attachment_event(
        "empty", dict(file_name="a.csv", file_id="x", file_size=len(data)), "/analyze"
    )
    agent.run(db, event)
    assert any(
        "לא נמצאו תנועות תקינות" in m["text"] and "שורה 2" in m["text"]
        for m in db.all("messages")
    )
    assert not db.all("reports")


def test_preview_learns_numbered_merchant_rules(context, monkeypatch):
    from financial_agent import agent, attachments
    from financial_agent.store import key

    _, db = context
    data = make_excel(
        [
            ["תאריך", "בית עסק", "סכום", "ענף"],
            ["01/11/2026", "חנות א", 250, None],
            ["02/11/2026", "חנות ב", 50, None],
            ["03/11/2026", "חנות ג", 200, "מסעדות"],
        ]
    )
    monkeypatch.setattr(attachments, "download", lambda _: data)
    e = attachments.attachment_event(
        "first",
        dict(file_name="preview.xlsx", file_id="a", file_size=len(data)),
        "/analyze",
    )
    agent.run(db, e)
    msg = db.get("messages/" + key("first"))
    assert "מסעדות" in msg["text"] and "60.0%" in msg["text"]
    assert "1. חנות א" in msg["text"]
    db.put("messages/" + key("first"), dict(msg, telegram=1234))
    agent.chat(db, dict(id="wrong", reply=1234, question="1 דלק, 3 ביגוד"))
    assert not db.merchant_rules()
    agent.chat(db, dict(id="ok", reply=1234, question="1 דלק, 2 ביגוד"))
    agent.run(db, dict(e, id="second"))
    text = db.get("messages/" + key("second"))["text"]
    assert "דלק" in text and "ביגוד" in text and "ללא סיווג" not in text
    assert not db.all("transactions")


def test_sector_and_brand_rules_and_refunds(context):
    from datetime import date

    from financial_agent.ledger import ingest, summary

    _, db = context
    for i, (merchant, category, amt) in enumerate(
        [
            ("סופר פארם", "health", 1000),
            ("פנגו", "transport", 1000),
            ("סונול חיפה", "fuel", 1000),
            ("שופרסל שלי", "groceries", 2000),
            ("שופרסל שלי", "groceries", -500),
            ("ספק לא מוכר", "unknown", 1000),
        ]
    ):
        row = ingest(
            db,
            dict(
                id=str(i),
                source="apple-pay",
                card_alias="a",
                date="2026-11-01",
                billing="2026-11-01",
                currency="ILS",
                merchant=merchant,
                amount=amt,
            ),
        )
        assert row["category"] == category
    s = summary(db, date(2026, 11, 1), date(2026, 11, 30))
    assert s["refunds"] == 500 and s["total"] == 5500
    assert s["gross"]["groceries"] == 2000 and s["merchants"][0]["amount"] == 1500


def test_owner_finance_telegram_controls(context, monkeypatch):
    from financial_agent import agent

    client, db = context
    db.put("system/finance_agent", dict(mode="full"))
    monkeypatch.setattr(agent, "now", lambda: now().replace(hour=13))
    buy(client)
    message = next(m for m in db.all("messages") if m["id"].startswith("ask-"))
    assert message["buttons"] and "Google" not in message["text"]

    def update(num, query):
        chat = dict(id=42, type="private")
        return client.post(
            "/v1/webhooks/telegram",
            headers={"X-Telegram-Bot-Api-Secret-Token": "secret"},
            json=dict(
                update_id=num,
                callback_query={
                    "id": "cb",
                    "data": query,
                    "from": {"id": 42},
                    "message": {"chat": chat},
                },
            ),
        )

    assert (
        update(1, message["buttons"][0][1]["callback_data"]).json()["status"] == "done"
    )
    assert active(db)[0]["category"] == "unknown"
    token = db.keys("finance_approvals")[0].split("/")[-1]
    assert update(2, "/fin ok " + token).json()["status"] == "done"
    assert active(db)[0]["category"] == "fuel" and not db.all("rules")
    assert update(3, "/fin ok " + token).json()["status"] == "done"
    assert not db.all("rules")


def test_conflicting_statement_preview_and_late_job(context):
    client, db = context
    data = dict(provider="isracard", period="2026-01")

    def post(path, merchant, **fields):
        rows = f"date,merchant,amount\n2026-01-02,{merchant},12\n"
        return client.post(
            "/v1/" + path,
            data={**data, **fields},
            files={"file": ("demo.csv", rows.encode())},
        )

    # A different import completes between preview and confirmation.
    preview = post("dashboard/preview", "Market").json()
    assert post("statements", "Fuel").json()["status"] == "done"
    before = db.all("transactions")
    late = post("dashboard/confirm", "Market", key=preview["key"]).json()
    job = client.get("/v1/dashboard/jobs/" + late["id"]).json()
    assert job == {"status": "review", "reason": "statement_conflict"}
    conflict = post("dashboard/preview", "Market")
    assert conflict.status_code == 409
    assert conflict.json()["detail"] == "statement_conflict"
    assert post("dashboard/preview", "Fuel").status_code == 200
    assert post("statements", "Fuel").json()["status"] == "done"
    assert post("dashboard/preview", "Market", control="13").status_code == 422
    assert db.all("transactions") == before and len(before) == 1


def test_preview_with_warnings_skips_pdf(context, monkeypatch):
    from financial_agent import agent, attachments, reports

    _, db = context
    data = b"date,merchant,amount\n01/11/2026,Test,100\n,Test,5\n"
    monkeypatch.setattr(attachments, "download", lambda _: data)
    monkeypatch.setattr(reports, "render", lambda s: pytest.fail("unnecessary PDF"))
    e = attachments.attachment_event(
        "warn", dict(file_name="a.csv", file_id="x", file_size=len(data)), "/analyze"
    )
    agent.run(db, dict(e, output="pdf"))
    assert any("resolve row warnings" in m["text"] for m in db.all("messages"))


def test_foreign_amount_format():
    from financial_agent.ledger import money

    assert money(-120, "EUR") == "-1.20 EUR"
    assert money(123456, "ILS") == money(123456) == "₪1,234.56"

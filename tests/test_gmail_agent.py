import pytest

from financial_agent import google_link as g
from financial_agent import runtime
from financial_agent import workspace as w
from financial_agent.agents.gmail import agent
from financial_agent.agents.gmail.graph import graph
from financial_agent.store import Store


@pytest.fixture
def pilot(tmp_path, monkeypatch):
    monkeypatch.setenv("GOOGLE_ROLLOUT", "owner")
    monkeypatch.setattr(g, "wrap", lambda db, purpose, data, decrypt=False: data)
    db = Store(tmp_path)
    db.put(
        g.PATH,
        dict(
            version="v",
            epoch=0,
            services=["gmail", "calendar"],
            ai=True,
            grant=g.seal(db, "grant", {"email": "test@example.org"}),
        ),
    )
    monkeypatch.setattr(agent, "mode", lambda store: "reads")
    out = []
    monkeypatch.setattr(w, "say", lambda db, text, *rows: out.append((text, rows)))
    token = runtime.current.set(runtime.AgentState())
    try:
        yield db, out
    finally:
        runtime.current.reset(token)


def test_scoped_search(pilot, monkeypatch):
    db, out = pilot
    assert graph() is graph()
    w.save(
        db,
        "v",
        {
            "selected": {"kind": "event", "id": "calendar"},
            "last_read": {"action": "list_events", "query": "secret"},
        },
    )

    def ask(store, role, payload):
        assert (
            role == "gmail-search"
            and "secret" not in payload
            and "calendar" not in payload
        )
        return {"action": "search_threads", "query": "from:test"}

    monkeypatch.setattr(w.intelligence, "ask", ask)
    seen = []

    def call(db, v, name, args):
        seen.append(name)
        return {"threads": [{"id": "a", "messages": [{"subject": "Hello"}]}]}

    monkeypatch.setattr(w, "call", call)
    w.respond(db, "Find emails from test")
    assert seen == ["search_threads"] and "Hello" in out[-1][0]
    assert not w.load(db, "v").get("selected")
    assert not db.all("history")


def test_ambiguous_mail_planned_once(pilot, monkeypatch):
    db, out = pilot
    seen = []

    def ask(store, role, payload):
        seen.append(role)
        return {"action": "list_labels"}

    monkeypatch.setattr(w.intelligence, "ask", ask)
    monkeypatch.setattr(w, "call", lambda *a: {"labels": []})
    w.respond(db, "What labels exist?")
    assert seen == ["google-action"] and out


def test_no_fallback_after_mcp_failure(pilot, monkeypatch):
    db, out = pilot
    seen = []

    def call(*a):
        seen.append(True)
        raise TimeoutError

    monkeypatch.setattr(w, "call", call)
    with pytest.raises(TimeoutError):
        w.respond(db, "inbox")
    assert len(seen) == 1 and not out


@pytest.mark.parametrize(
    "change", [dict(ai=False), dict(version="new"), dict(services=["calendar"])]
)
def test_recheck_after_read(pilot, monkeypatch, change):
    db, out = pilot

    def call(*a):
        db.update_atomic(g.PATH, lambda data: data.update(change))
        return {"threads": []}

    monkeypatch.setattr(w, "call", call)
    with pytest.raises(PermissionError):
        w.respond(db, "inbox")
    assert not out


@pytest.mark.parametrize("action,index", [("open", 1), ("summarize", 0)])
def test_mail_plan_never_uses_calendar(pilot, monkeypatch, action, index):
    db, out = pilot
    ref = dict(kind="event", id="e")
    w.save(db, "v", dict(items=[ref], selected=ref))
    monkeypatch.setattr(
        w.intelligence, "ask", lambda *a: dict(action=action, index=index)
    )
    monkeypatch.setattr(w, "call", lambda *a: pytest.fail("wrong domain"))
    w.respond(db, "Show me this email")
    assert out[-1][0] == w.ASK


def test_open_selected_mail(pilot, monkeypatch):
    db, out = pilot
    w.save(db, "v", dict(selected=dict(kind="message", id="m")))
    monkeypatch.setattr(w.intelligence, "ask", lambda *a: dict(action="open"))
    monkeypatch.setattr(w, "call", lambda *a: dict(plaintextBody="Sample"))
    w.respond(db, "Open this email")
    assert "Sample" in out[-1][0]


@pytest.mark.parametrize("after", ["legacy", "reads", "full"])
def test_proposal_rollback_and_replay(pilot, monkeypatch, after):
    db, out = pilot
    monkeypatch.setattr(agent, "mode", lambda store: "full")
    seen = []

    def ask(store, role, value):
        assert role == "gmail-compose"
        return dict(
            action="send_message", to=["a@example.org"], subject="Lunch", body="At noon"
        )

    monkeypatch.setattr(w.intelligence, "ask", ask)
    monkeypatch.setattr(w, "call", lambda db, v, name, args: seen.append(name))
    w.respond(db, "Send email to a@example.org titled Lunch saying At noon")
    assert not seen
    approval = out[-1][1][0][0][0]["callback_data"]
    monkeypatch.setattr(agent, "mode", lambda store: after)
    w.respond(db, approval, True)
    w.respond(db, approval, True)
    assert seen == ["send_message"] and out[-1][0] == w.EXPIRED


def test_contextual_reply(pilot, monkeypatch):
    db, out = pilot
    monkeypatch.setattr(agent, "mode", lambda store: "full")
    w.save(db, "v", dict(selected={"kind": "message", "id": "m"}))

    def ask(store, role, value):
        if role == "gmail-reply":
            assert "Synthetic" in value
            return {"body": "תודה"}
        return {"action": "draft_reply"}

    monkeypatch.setattr(w.intelligence, "ask", ask)
    seen = []

    def call(db, v, name, args):
        seen.append(name)
        return dict(plaintextBody="Synthetic", sender="test@example.org", id="m")

    monkeypatch.setattr(w, "call", call)
    w.respond(db, "ענה למייל בתודה")
    assert "תודה" in out[-1][0] and set(seen) == {"get_message"}
    w.respond(db, out[-1][1][0][0][2]["callback_data"], True)
    assert "pending" not in w.load(db, "v") and set(seen) == {"get_message"}


@pytest.mark.parametrize(
    "action,kind",
    [
        ("update_draft", "draft"),
        ("label_message", "message"),
        ("unlabel_message", "message"),
    ],
)
def test_stale_proposals(pilot, monkeypatch, action, kind):
    db, out = pilot
    monkeypatch.setattr(agent, "mode", lambda store: "full")
    w.save(db, "v", dict(selected=dict(kind=kind, id="id")))
    calls = []

    def call(db, v, name, args):
        calls.append(name)
        return dict(subject=str(len(calls)))

    monkeypatch.setattr(w, "call", call)
    w.respond(
        db,
        w.Plan(
            action=action,
            label="Z",
            body="Hello",
            subject="Hello",
            to=["a@example.org"],
        ).model_dump_json(),
    )
    w.respond(db, out[-1][1][0][0][0]["callback_data"], True)
    assert calls == ["get_" + kind] * 2 and out[-1][0] == w.EXPIRED


def test_uncertain_write_is_not_replayed(pilot, monkeypatch):
    db, out = pilot
    monkeypatch.setattr(agent, "mode", lambda store: "full")
    calls = []

    def send(db, v, name, args):
        calls.append(name)
        raise TimeoutError

    monkeypatch.setattr(w, "call", send)
    w.respond(
        db,
        w.Plan(
            action="send_message", body="Hello", subject="Hello", to=["a@example.org"]
        ).model_dump_json(),
    )
    cb = out[-1][1][0][0][0]["callback_data"]
    with pytest.raises(TimeoutError):
        w.respond(db, cb, True)
    w.respond(db, cb, True)
    assert calls == ["send_message"] and out[-1][0] == w.EXPIRED


@pytest.mark.parametrize("change", ["ai", "session"])
def test_revoked_during_preview(pilot, monkeypatch, change):
    db, out = pilot
    monkeypatch.setattr(agent, "mode", lambda store: "full")
    w.save(db, "v", dict(selected=dict(kind="message", id="m")))

    def ask(store, role, value):
        if role == "gmail-reply":
            return {"body": "Thank you"}
        return {"action": "draft_reply"}

    monkeypatch.setattr(w.intelligence, "ask", ask)
    reads = []

    def call(*args):
        reads.append(True)
        if len(reads) == 2:
            if change == "ai":
                db.update_atomic(g.PATH, lambda row: row.update(ai=False))
            else:
                db.put("context/session", dict(number=1))
        return dict(plaintextBody="Synthetic", sender="test@example.org")

    monkeypatch.setattr(w, "call", call)
    w.respond(db, "Draft a reply to this email")
    assert not w.load(db, "v").get("pending") and out[-1][0] == w.EXPIRED


@pytest.mark.parametrize(
    "request_text", ["Draft a reply to this email", "נסח תשובה למייל"]
)
def test_reply_planner(request_text):
    assert agent.planner(request_text, {}, "full") == "gmail-intent"


def test_owner_rollout(tmp_path, monkeypatch):
    from financial_agent import identity

    db = Store(tmp_path)
    assert agent.mode(db) == "legacy"
    for value in ("reads", "full", "legacy", ["bad"], None, "unknown"):
        db.put("system/gmail_agent", dict(mode=value))
        assert agent.mode(db) == (value if value in ("reads", "full") else "legacy")
    db.put("system/gmail_agent", dict(mode="full"))
    for uid in ("a" * 32, "b" * 32):
        assert agent.mode(db.scoped(identity.UserContext(uid, "11"))) == "legacy"

    def error(*args):
        raise TimeoutError

    monkeypatch.setattr(db, "get", error)
    assert agent.mode(db) == "legacy"


def test_safe_metadata(pilot, monkeypatch):
    import json

    from financial_agent import observe, telemetry

    db, _ = pilot
    entries = []
    monkeypatch.setattr(
        observe.logger, "log", lambda level, text: entries.append(json.loads(text))
    )
    monkeypatch.setattr(w, "call", lambda *a: {"threads": []})
    w.respond(db, "find mail SENSITIVE")
    stages = {e["stage"] for e in entries}
    assert {
        "supervisor.route",
        "gmail.agent",
        "gmail.context",
        "gmail.search",
    } <= stages
    assert "SENSITIVE" not in json.dumps(entries)
    event = next(e for e in entries if e["stage"] == "gmail.agent")
    assert event["agent"] == "gmail" and event["agent_version"] == "v1"
    event.update(recipient="SENSITIVE", skill="SENSITIVE")
    projected = telemetry.safe(
        {"timestamp": "2026-12-01T00:00:00Z", "jsonPayload": event}
    )
    assert projected["stage"] == "gmail.agent" and "SENSITIVE" not in str(projected)


def test_reset_while_planning_aborts(pilot, monkeypatch):
    db, out = pilot

    def ask(*args):
        db.put("context/session", dict(number=4))
        return dict(action="search_threads", query="abc")

    monkeypatch.setattr(w.intelligence, "ask", ask)
    monkeypatch.setattr(w, "call", lambda *a: pytest.fail("used expired request"))
    w.respond(db, "Find emails from test")
    assert out[-1][0] == w.EXPIRED


def test_guard_blocks_write_and_wrong_store(pilot):
    from financial_agent.agents.contracts import ExecutionContext
    from financial_agent.agents.gmail import tools
    from financial_agent.agents.gmail.context import Session, active

    db, _ = pilot
    token = active.set(Session(db, ExecutionContext.capture(db, "v"), True, {}))
    try:
        with pytest.raises(PermissionError):
            tools.guard(db, "v", "send_message")
        with pytest.raises(PermissionError):
            tools.guard(object(), "v", "search_threads")
        with pytest.raises(PermissionError):
            tools.guard(db, "other", "get_message")
    finally:
        active.reset(token)


@pytest.mark.parametrize("action", ["clarify", "search_threads"])
def test_reset_during_clarification_does_not_restore_old_mail(
    pilot, monkeypatch, action
):
    db, out = pilot
    ctx = dict(selected=dict(kind="message", id="m"))
    if action == "search_threads":
        ctx.update(clarifying="find mail", clarifying_domain="gmail")
    w.save(db, "v", ctx)

    def ask(*args):
        db.put("context/session", dict(number=2))
        return dict(action=action)

    monkeypatch.setattr(w.intelligence, "ask", ask)
    w.respond(db, "Find emails from test")
    assert w.load(db, "v") == {} and out[-1][0] == w.EXPIRED


@pytest.mark.parametrize(
    "name,title",
    [
        ("reply", "Send reply"),
        ("forward", "Forward email"),
        ("trash_message", "Move to trash"),
        ("label_message", "Add label"),
        ("unlabel_message", "Remove label"),
        ("create_draft", "Save draft"),
        ("update_draft", "Update draft"),
        ("send_message", "Send email"),
    ],
)
def test_readable_approval(pilot, monkeypatch, name, title):
    db, out = pilot
    w.save(
        db,
        "v",
        dict(
            selected=dict(
                kind="draft" if name == "update_draft" else "message", id="opaque-id"
            )
        ),
    )
    old = dict(
        sender="sender@example.org",
        subject="Old subject",
        plaintextBody="ORIGINAL TEXT",
        snippet="PRIVATE SNIPPET",
    )
    monkeypatch.setattr(w, "call", lambda *a: old)
    w.respond(
        db,
        w.Plan(
            action=name,
            to=["a@example.org", "b@example.org"],
            subject="Lunch",
            body="Meet at noon.\nBring notes.",
            label="STARRED",
        ).model_dump_json(),
    )
    text, rows = out[-1]
    pending = w.load(db, "v")["pending"]
    assert text.startswith(title) and "test@example.org" in text
    assert all(
        x not in text
        for x in (
            "opaque-id",
            "PRIVATE SNIPPET",
            "plaintextBody",
            "replyAll",
            "messageId",
        )
    )
    assert ("ORIGINAL TEXT" in text) == (name == "forward")
    for recipient in pending["args"].get("to", []):
        assert recipient in text
    if name.startswith(("label", "unlabel")):
        assert "STARRED" in text
    if name == "reply":
        assert "Old subject" in text and "Meet at noon.\nBring notes." in text
        assert len(text) < 260
    assert rows[0][0][0]["text"] == title


def test_hebrew_approval_never_truncates_body(pilot, monkeypatch):
    db, out = pilot
    body = "אבג " * 750
    monkeypatch.setattr(
        w.intelligence,
        "ask",
        lambda *a: dict(
            action="send_message", subject="בדיקה", to=["a@example.org"], body=body
        ),
    )
    w.respond(db, "שלח מייל בדיקה")
    text, rows = out[-1]
    assert text.startswith("שליחת מייל") and body in text and "a@example.org" in text
    assert rows[0][0][0]["text"] == "שליחת מייל"
    assert "5 דקות" in text


def test_long_original_reply_is_compact(pilot, monkeypatch):
    db, out = pilot
    w.save(db, "v", dict(selected=dict(kind="message", id="opaque-id")))
    monkeypatch.setattr(
        w,
        "call",
        lambda *a: dict(
            sender="a@example.org", subject="Schedule", plaintextBody="x" * 9000
        ),
    )
    w.respond(db, w.Plan(action="reply", body="Sure").model_dump_json())
    assert "Sure" in out[-1][0] and out[-1][1]
    w.respond(db, w.Plan(action="forward", to=["b@example.org"]).model_dump_json())
    assert not out[-1][1] and not w.load(db, "v").get("pending")


@pytest.mark.parametrize("subject", ["Title\nTo · other@example.org", "Title\u202e"])
def test_unsafe_mail_headers_do_not_offer_confirmation(pilot, subject):
    db, out = pilot
    w.respond(
        db,
        w.Plan(
            action="send_message", subject=subject, to=["a@example.org"], body="Body"
        ).model_dump_json(),
    )
    assert not out[-1][1] and "pending" not in w.load(db, "v")


@pytest.mark.parametrize("content", ["snippet", "plaintextBody", None])
def test_trash_requires_identifiable_message(pilot, monkeypatch, content):
    db, out = pilot
    w.save(db, "v", dict(selected=dict(kind="message", id="opaque-id")))
    old = {"id": "opaque-id"}
    if content:
        old[content] = "Unmarked receipt\n" + "x" * 400
    monkeypatch.setattr(w, "call", lambda *a: old)
    w.respond(db, w.Plan(action="trash_message").model_dump_json())
    text, rows = out[-1]
    if content:
        assert "Unmarked receipt" in text and len(text) < 300 and rows
    else:
        assert not rows and not w.load(db, "v").get("pending")


@pytest.mark.parametrize(
    "request_text", ["Change only the subject to Blue", "שנה רק את הנושא ל-Blue"]
)
@pytest.mark.parametrize("calendar_mode", ["reads", "full"])
def test_edit_draft_after_calendar(pilot, monkeypatch, request_text, calendar_mode):
    import json

    db, out = pilot
    monkeypatch.setattr(agent, "mode", lambda store: "full")
    db.put("system/calendar_agent", {"mode": calendar_mode})
    w.save(db, "v", {"last_read": {"action": "list_events", "query": "private-event"}})
    draft = dict(
        action="create_draft", subject="Green", body="Hello", to=["demo@example.org"]
    )
    roles = []

    def ask(store, role, payload):
        roles.append(role)
        if len(roles) == 1:
            return draft
        assert role == "gmail-compose"
        assert "private-event" not in payload
        previous = json.loads(payload)["previous"]
        assert all(previous[k] == v for k, v in draft.items())
        return {**draft, "subject": "Blue"}

    monkeypatch.setattr(w.intelligence, "ask", ask)
    monkeypatch.setattr(w, "call", lambda *a: pytest.fail("unexpected Google call"))
    w.respond(db, "Draft an email to demo@example.org titled Green saying Hello")
    original = w.load(db, "v")["pending"]["nonce"]
    w.respond(db, "/nx g_edit " + original, True)
    w.respond(db, request_text)
    pending = w.load(db, "v")["pending"]
    assert len(roles) == 2 and pending["nonce"] != original
    assert pending["args"] == dict(to=draft["to"], subject="Blue", body="Hello")
    w.respond(db, "/nx g_cancel " + pending["nonce"], True)
    assert "pending" not in w.load(db, "v")
    w.respond(db, "/nx g_approve " + original, True)
    assert out[-1][0] == w.EXPIRED


@pytest.mark.parametrize(
    "request_text", ["Show my calendar tomorrow", "מה יש לי ביומן מחר?"]
)
def test_explicit_calendar_switch_during_draft_edit(pilot, monkeypatch, request_text):
    db, _ = pilot
    monkeypatch.setattr(agent, "mode", lambda store: "full")
    db.put("system/calendar_agent", {"mode": "full"})
    w.save(db, "v", {"edit": {"action": "create_draft", "body": "private-body"}})

    def interpret(store, q, ctx, ai, *, role):
        assert role == "calendar-agenda"
        return w.Plan(action="clarify", missing="date")

    monkeypatch.setattr(w, "interpret", interpret)
    w.respond(db, request_text)


@pytest.mark.parametrize("request_text", ["Move it to 11:30", "העבר לשעה 11:30"])
def test_calendar_edit_after_mail(pilot, monkeypatch, request_text):
    import json

    db, _ = pilot
    monkeypatch.setattr(agent, "mode", lambda store: "full")
    db.put("system/calendar_agent", {"mode": "full"})
    w.save(
        db,
        "v",
        {
            "edit": {"action": "create_event", "subject": "Study"},
            "last_read": {"action": "search_threads", "query": "private-mail"},
        },
    )
    roles = []

    def ask(store, role, payload):
        roles.append(role)
        assert "private-mail" not in payload
        assert json.loads(payload)["previous"]["subject"] == "Study"
        return {"action": "clarify", "missing": "date"}

    monkeypatch.setattr(w.intelligence, "ask", ask)
    w.respond(db, request_text)
    assert roles == ["calendar-schedule"]

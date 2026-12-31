import pytest

from financial_agent import google_link as g
from financial_agent import runtime
from financial_agent import workspace as w
from financial_agent.agents.calendar import agent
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
    db.put("system/calendar_agent", dict(mode="reads"))
    out = []
    monkeypatch.setattr(w, "say", lambda db, text, *rows: out.append((text, rows)))
    token = runtime.current.set(runtime.AgentState())
    try:
        yield db, out
    finally:
        runtime.current.reset(token)


def test_private(pilot, monkeypatch):
    db, out = pilot
    assert agent.graph() is agent.graph()
    w.save(
        db,
        "v",
        {
            "selected": {"kind": "message", "id": "secret"},
            "edit": {"action": "reply", "body": "secret"},
        },
    )
    calls = []

    def ask(db, role, value):
        assert role == "calendar-availability" and "secret" not in value
        return dict(
            action="suggest_time", start="2027-01-03T00:00", end="2027-01-04T00:00"
        )

    monkeypatch.setattr(w.intelligence, "ask", ask)
    monkeypatch.setattr(
        w, "call", lambda db, v, n, a: calls.append(n) or {"timeZone": "Asia/Jerusalem"}
    )
    w.respond(db, "When am I free?")
    assert not calls and "Sunday" in out[-1][0]
    w.respond(db, "09:00-17:00")
    assert calls == ["list_events"] and "09:00" in out[-1][0]
    assert db.get(agent.HOURS)["hours"] == ["09:00", "17:00"]
    monkeypatch.setattr(w, "call", lambda *a: dict(events=[], nextPageToken="next"))
    w.respond(db, "When am I free?")
    assert out[-1][0] == agent.PARTIAL


def test_guests(pilot, monkeypatch):
    db, out = pilot
    calls = []

    def call(db, v, name, args):
        calls.append(name)
        if name == "list_events":
            return {"events": []}
        assert "pageSize" not in args
        return {"omittedAttendees": ["g@example.org"]}

    monkeypatch.setattr(w, "call", call)
    monkeypatch.setattr(
        w.intelligence,
        "ask",
        lambda *args: dict(
            action="suggest_time",
            start="2027-01-03T09:00",
            end="2027-01-03T11:00",
            explicit_hours=True,
            check_guests=True,
            to=["g@example.org"],
        ),
    )
    w.respond(db, "Check my availability with g@example.org")
    assert calls == ["list_events", "suggest_time"] and "unknown" in out[-1][0]


def test_agenda(pilot, monkeypatch):
    db, out = pilot
    monkeypatch.setattr(w, "call", lambda *a: {"timeZone": "Asia/Jerusalem"})
    w.respond(db, "calendar today")
    assert "No meetings" in out[-1][0]
    db.put("system/calendar_agent", dict(mode="invalid"))
    assert agent.mode(db) == "legacy"


def test_no_cross_domain_open(pilot, monkeypatch):
    db, out = pilot
    w.save(db, "v", dict(items=[dict(kind="message", id="m")]))
    monkeypatch.setattr(
        w.intelligence, "ask", lambda *args: dict(action="open", index=1)
    )
    monkeypatch.setattr(w, "call", lambda *a: pytest.fail("Unexpected tool"))
    w.respond(db, "open meeting 1")
    assert out[-1][0] == w.ASK
    monkeypatch.setattr(
        w.intelligence,
        "ask",
        lambda *args: dict(
            action="suggest_time",
            start="2027-01-03T09:00",
            end="2027-01-03T11:00",
            explicit_hours=True,
            check_guests=True,
            to=["invented@example.org"],
        ),
    )
    w.respond(db, "When am I free?")
    assert out[-1][0] == w.ASK


def test_repeat():
    from datetime import datetime as D

    from financial_agent.agents.calendar.repeat import Repeat, expand

    a, b = D(2027, 1, 3, 10), D(2027, 1, 3, 11)
    rule, values = expand(
        Repeat(frequency="biweekly", weekdays=["SU", "TU"], count=3), a, b
    )
    assert [v.day for v, _ in values] == [3, 5, 17] and "COUNT=3" in rule
    assert (
        "UNTIL=20270131T215959Z"
        in expand(Repeat(frequency="monthly", until="2027-01-31"), a, b)[0]
    )
    with pytest.raises(ValueError):
        expand(Repeat(frequency="daily"), a, b)
    with pytest.raises(ValueError):
        expand(Repeat(frequency="daily", ongoing=True, count=2), a, b)


@pytest.mark.parametrize(
    "case",
    [
        "approve",
        "cancel",
        "edit",
        "stale",
        "expired",
        "conflict",
        "changed",
        "uncertain",
        "rollback",
        "series",
        "occurrence",
        "delete",
        "rsvp",
    ],
)
def test_approval(pilot, monkeypatch, case):
    db, out = pilot
    db.put("system/calendar_agent", dict(mode="full"))
    calls = []
    old = dict(
        id="item",
        summary="Original",
        start={"dateTime": "2027-01-03T08:00"},
        end={"dateTime": "2027-01-03T09:00"},
    )
    if case == "series":
        old.update(recurrence=["RRULE:FREQ=DAILY"])
    if case == "occurrence":
        old.update(recurringEventId="parent", originalStartTime=old["start"])
    w.save(db, "v", dict(selected={"kind": "event", "id": "item"}))
    page = {"events": []}
    clash = dict(
        id="other",
        summary="Busy",
        start={"dateTime": "2027-01-03T10:00"},
        end={"dateTime": "2027-01-03T11:00"},
    )
    if case == "conflict":
        page["events"] = [clash]

    def call(db, v, name, args):
        if name == "list_events":
            return page
        if name == "get_event":
            return dict(old)
        calls.append((name, args))
        if case == "uncertain":
            raise TimeoutError

    monkeypatch.setattr(w, "call", call)
    plan = dict(action="update_event", start="2027-01-03T10:00", end="2027-01-03T11:00")
    if case == "approve":
        plan.update(
            action="create_event",
            subject="Test",
            repeat=dict(frequency="weekly", count=4),
        )
    if case == "delete":
        plan = dict(action="delete_event")
    if case == "rsvp":
        plan = dict(action="respond_to_event", response="accepted")
    monkeypatch.setattr(w.intelligence, "ask", lambda *a: plan)
    w.respond(db, "Change my calendar meeting")
    assert not calls
    if case == "series":
        assert "pending" not in w.load(db, "v")
        return
    if case == "conflict":
        assert "pending" not in w.load(db, "v")
        cmd = out[-1][1][0][-1][0]["callback_data"]
        w.respond(db, cmd, True)
        assert not calls
    pending = w.load(db, "v")["pending"]
    assert "notificationLevel" not in out[-1][0] and "📅" in out[-1][0]
    if case == "stale":
        old["summary"] = "Changed"
    if case == "changed":
        page["events"] = [clash]
    if case == "expired":
        pending["until"] = 0
        w.save(db, "v", dict(pending=pending))
    if case == "rollback":
        db.delete("system/calendar_agent")
    cmd = (
        "/nx g_"
        + (case if case in ("edit", "cancel") else "approve")
        + " "
        + pending["nonce"]
    )
    if case == "uncertain":
        with pytest.raises(TimeoutError):
            w.respond(db, cmd, True)
    else:
        w.respond(db, cmd, True)
    w.respond(db, "/nx g_approve " + pending["nonce"], True)
    assert len(calls) == int(
        case not in ("cancel", "edit", "stale", "changed", "expired")
    )
    if calls:
        assert calls[0][0] == plan["action"]
        if case != "approve":
            assert calls[0][1]["eventId"] == "item"


def test_edit_pinned(pilot, monkeypatch):
    db, out = pilot
    db.put("system/calendar_agent", dict(mode="full"))
    w.save(db, "v", dict(items=[dict(kind="event", id=x) for x in ("first", "second")]))
    plan = dict(action="update_event", index=1, subject="Change")
    monkeypatch.setattr(w.intelligence, "ask", lambda *a: plan)
    monkeypatch.setattr(
        w,
        "call",
        lambda db, v, name, args: dict(
            id=args["eventId"],
            start=dict(dateTime="2027-01-03T11:00"),
            end=dict(dateTime="2027-01-03T12:00"),
        ),
    )
    w.respond(db, "change meeting 1")
    w.respond(db, "/nx g_edit " + w.load(db, "v")["pending"]["nonce"], True)
    plan.update(index=2)
    w.respond(db, "change title to hello")
    assert not w.load(db, "v").get("pending")


def test_no_implicit_single_event(pilot, monkeypatch):
    db, out = pilot
    db.put("system/calendar_agent", dict(mode="full"))
    monkeypatch.setattr(
        w.intelligence,
        "ask",
        lambda *args: dict(
            action="create_event",
            subject="Test",
            start="2027-01-03T10:00",
            end="2027-01-03T11:00",
        ),
    )
    monkeypatch.setattr(w, "call", lambda *a: {"events": []})
    w.respond(db, "Schedule a meeting every Sunday")
    assert not w.load(db, "v").get("pending")


def test_private_cal_trace(pilot, monkeypatch):
    import json

    from financial_agent import observe, telemetry

    db, out = pilot
    entries = []
    monkeypatch.setattr(
        observe.logger, "log", lambda level, text: entries.append(json.loads(text))
    )
    monkeypatch.setattr(
        w,
        "call",
        lambda *a: dict(
            events=[dict(id="secret", summary="PRIVATE", start=dict(date="2027-01-01"))]
        ),
    )
    w.respond(db, "calendar today")
    assert "PRIVATE" in out[-1][0] and "PRIVATE" not in str(entries)
    event = next(row for row in entries if row["stage"] == "calendar.agent")
    assert event["agent"] == "calendar"
    view = telemetry.safe(
        {
            "timestamp": "2026-12-01T00:00:00Z",
            "jsonPayload": dict(event, subject="PRIVATE"),
        }
    )
    assert view["stage"] == "calendar.agent" and "PRIVATE" not in str(view)
    assert any(row["stage"] == "calendar.validate" for row in entries)


def test_pilot_routing():
    from financial_agent import google_intent

    for q in (
        "Find me time for a dentist appointment next week",
        "Find me time for a run",
        "מתי יש לי שעה פנויה השבוע?",
        "Accept tomorrow's invitation",
        "קבע אימון יומי מחר בתשע",
    ):
        assert google_intent.private(q)
        assert agent.planner(q, {}, "full").startswith("calendar-")
    assert agent.planner("schedule from this email", {}, "full") == ""
    assert agent.planner("email my calendar", {}, "full") == ""
    assert (
        agent.planner("Schedule a weekly meeting", {}, "full") == "calendar-recurrence"
    )
    assert agent.planner("Schedule a meeting", {}, "legacy") == ""


def test_model_comparison():
    from evals.calendar_live import pairs
    from financial_agent.workspace import basic_read

    tasks = list(pairs())
    assert len(tasks) == 10
    for baseline, role, fields in tasks:
        assert baseline == "google-action" and role in agent.CALENDAR.skills
        assert fields["connected"] == ["calendar"]
        assert basic_read(fields["request"].lower(), {}) is None
        assert (
            agent.planner(
                fields["request"], {"selected": {"kind": "event", "id": "x"}}, "full"
            )
            == role
        )


def test_owner_rollout(tmp_path, monkeypatch):
    from financial_agent import identity

    db = Store(tmp_path)
    assert agent.mode(db) == "legacy"
    for value in ("reads", "full", "legacy", ["bad"], None, "unknown"):
        db.put("system/calendar_agent", dict(mode=value))
        assert agent.mode(db) == (value if value in ("reads", "full") else "legacy")
    db.put("system/calendar_agent", dict(mode="full"))
    for uid in ("a" * 32, "b" * 32):
        assert agent.mode(db.scoped(identity.UserContext(uid, "11"))) == "legacy"

    def error(*args):
        raise TimeoutError

    monkeypatch.setattr(db, "get", error)
    assert agent.mode(db) == "legacy"


@pytest.mark.parametrize(
    "request_text,action",
    [
        ("Accept the selected calendar invitation", "respond_to_event"),
        ("העבר את הפגישה שנבחרה ליום שלישי", "update_event"),
    ],
)
def test_model_index_cannot_replace_selection(request_text, action):
    p = agent.CalendarPlan(action=action, index=1)
    ctx = dict(
        items=[dict(kind="event", id="wrong")], selected=dict(kind="event", id="right")
    )
    assert agent.validate_target(p, request_text, ctx).index == 0
    with pytest.raises(ValueError):
        agent.validate_target(p, "Accept the invitation", dict(items=ctx["items"]))
    assert agent.validate_target(p, "Accept invitation 1", ctx).index == 1


def test_read_bounds_and_duration():
    p = agent.CalendarPlan(
        action="suggest_time", start="2027-01-04T00:00:00", end="2027-01-04T23:59:59"
    )
    assert agent.validate_target(p, "When am I free?", {}).end == "2027-01-05T00:00:00"
    q = agent.CalendarPlan(
        action="create_event", start="2027-01-04T10:00", query="Study", minutes=45
    )
    fixed = agent.validate_target(q, "Schedule Study for 45 minutes", {})
    assert fixed.subject == "Study" and fixed.end == "2027-01-04T10:45:00"


def test_calendar_rollback_trace_does_not_inherit_gmail_mode(pilot, monkeypatch):
    import json

    from financial_agent import observe

    db, _ = pilot
    db.put("system/gmail_agent", {"mode": "full"})
    db.put("system/calendar_agent", {"mode": "legacy"})
    entries = []
    monkeypatch.setattr(
        observe.logger, "log", lambda level, text: entries.append(json.loads(text))
    )
    monkeypatch.setattr(w, "call", lambda *args: dict(events=[]))
    w.respond(db, "calendar tomorrow")
    route = next(row for row in entries if row["stage"] == "supervisor.route")
    assert route["agent"] == "shared" and route["rollout"] == "legacy"


def test_invalid_calendar_selection_is_not_partial_availability(pilot, monkeypatch):
    from financial_agent import identity

    db, out = pilot

    def invalid(*args, **kwargs):
        raise ValueError("invalid selection")

    monkeypatch.setattr(agent.graph(), "invoke", invalid)
    agent.run(
        db, g.link(db), {}, w.Plan(action="open", index=1), identity.session(db), False
    )
    assert out[-1][0] == w.ASK

from datetime import datetime

import pytest

from financial_agent import api, household, identity
from financial_agent import google_link as g
from financial_agent import reminders as r
from financial_agent import scheduling as s
from financial_agent.store import Store


@pytest.fixture
def clock(tmp_path, monkeypatch):
    db = Store(tmp_path)
    monkeypatch.setenv("CHAT_ID", "11")
    monkeypatch.setenv("MULTI_USER_ENABLED", "1")
    monkeypatch.setattr(g, "wrap", lambda db, purpose, data, decrypt=False: data)
    t = datetime(2026, 12, 17, 21, 30, tzinfo=s.ZONE)
    out = []
    monkeypatch.setattr(
        household,
        "telegram",
        lambda method, **kw: out.append(kw) or {"message_id": len(out)},
    )
    return db, t, out


def test_time(clock):
    db, t, out = clock
    for q in ("Remind me to call Dad in two hours", "תזכיר לי בעוד שעתיים להתקשר לאבא"):
        assert s.parse(q, t)[1] == t.timestamp() + 7200
    assert s.parse("remind me tomorrow at 9 am to go", t)[1] == t.timestamp() + 41400
    assert not s.parse("remind me to go", t)


def test_delivery(clock):
    db, t, out = clock
    e = r.event(db, "remind me to call Dad in 2 hours", 123, t.timestamp(), None)
    assert "Dad" not in str(e)
    api.submit(e, db)
    api.submit(e, db)
    assert len(out) == 1 and "23:30" in out[0]["text"]
    assert "Dad" not in str(db.all("timers")) and not db.all("history")
    identity.reset(db, "reset")
    s.fire(db, t.timestamp())
    assert len(out) == 1
    s.fire(db, t.timestamp() + 7200)
    s.fire(db, t.timestamp() + 7200)
    assert len(out) == 2 and "Dad" in out[-1]["text"]


def test_cancel(clock):
    db, t, out = clock
    api.submit(r.event(db, "תזכיר לי בעוד שעתיים להתקשר", 1, t.timestamp(), None), db)
    cb = out[-1]["reply_markup"]["inline_keyboard"][0][-1]["callback_data"]
    api.submit(r.event(db, cb, 2, t.timestamp(), "click"), db)
    n = len(out)
    s.fire(db, t.timestamp() + 7300)
    assert len(out) == n


def test_members_and_catchup(clock):
    db, t, out = clock
    assert identity.claim(db, "22", identity.invite(db), "Test")
    identity.edit(
        db,
        lambda d: next(iter(d["members"].values())).update(status="active", consent=1),
    )
    a = identity.member(db, identity.resolve(db, "22").uid)
    for store in [db, a]:
        for i in (1, 2):
            api.submit(
                r.event(
                    store, f"remind me to call in {i} minutes", i, t.timestamp(), None
                ),
                store,
            )
    from financial_agent import membership

    membership.transition(db, a.owner, "suspend", 1)
    s.fire(a, t.timestamp() + 3600)
    s.fire(db, t.timestamp() + 3600)
    assert len(out) == 5 and "Missed reminders (2)" in out[-1]["text"]


def test_cloud_schedule(clock, monkeypatch):
    from google.cloud import tasks_v2

    db, t, out = clock
    monkeypatch.setattr(db, "cloud", True)
    for env in ("PROJECT_ID", "WORKER_URL", "TASK_SA"):
        monkeypatch.setenv(env, "stub")
    calls = []
    monkeypatch.setattr(
        tasks_v2,
        "CloudTasksClient",
        lambda: type(
            "Stub",
            (),
            dict(
                queue_path=lambda *a: "queue", create_task=lambda **kw: calls.append(kw)
            ),
        ),
    )
    api.dispatch(db, dict(id="id", timer="v", due=t.timestamp()))
    task = calls[0]["task"]
    assert task["schedule_time"].timestamp() == t.timestamp()
    assert task["name"].startswith("queue/tasks/")
    assert b'"timer": "v"' in task["http_request"]["body"]


def test_batches(clock):
    db, t, out = clock
    for i in range(5):
        api.submit(
            r.event(
                db,
                "remind me in 2 minutes to " + "a" * 590 + str(i),
                i,
                t.timestamp(),
                None,
            ),
            db,
        )
    s.fire(db, t.timestamp() + 3600)
    assert all("a" * 590 + str(i) in str(out[5:]) for i in range(5))
    assert not r.private(db, "Search my Gmail for reminders tomorrow at 9", {})


def test_workdays(clock):
    db, t, out = clock
    for q in [
        "Every weekday at 9 AM remind me to call",
        "תזכיר לי כל יום עבודה בשעה 09:00 להתקשר",
    ]:
        text, due, rule, clock_time = s.parse(q, t)
        assert rule == "workdays" and datetime.fromtimestamp(due, s.ZONE).weekday() == 6
        assert "remind" not in text
    api.submit(
        r.event(db, "Remind me every weekday at 09:00 to call", 1, t.timestamp(), None),
        db,
    )
    assert "Sunday" in out[-1]["text"]
    row = db.all("timers")[0]
    s.fire(db, row["due"])
    assert db.get("timers/" + row["id"])["due"] == row["due"] + 86400
    cb = out[-1]["reply_markup"]["inline_keyboard"][0][1]["callback_data"]
    api.submit(r.event(db, cb, 2, row["due"], "c"), db)
    assert sum(x["status"] == "pending" for x in db.all("timers")) == 2


def test_dst(clock):
    spring = datetime(2026, 3, 26, 22, tzinfo=s.ZONE)
    due = s.parse("remind me daily at 02:30 to go", spring)[1]
    assert datetime.fromtimestamp(due, s.ZONE).hour == 3
    assert datetime.fromtimestamp(s.next_due("daily", "02:30", due), s.ZONE).hour == 2


def test_skip_and_cancel(clock):
    db, t, out = clock
    api.submit(
        r.event(db, "remind me every Friday at 10:30 to run", 1, t.timestamp(), None),
        db,
    )
    row = db.all("timers")[0]
    cb = out[-1]["reply_markup"]["inline_keyboard"][0]
    api.submit(r.event(db, cb[1]["callback_data"], 2, t.timestamp(), "skip"), db)
    new = db.all("timers")[0]
    assert new["due"] == row["due"] + 7 * 86400
    api.submit(r.event(db, cb[2]["callback_data"], 3, t.timestamp(), "stale"), db)
    assert db.all("timers")[0] == new
    api.submit(r.event(db, "cancel my run reminder", 4, t.timestamp(), None), db)
    action = out[-1]["reply_markup"]["inline_keyboard"][0][-1]["callback_data"]
    api.submit(r.event(db, action, 5, t.timestamp(), "cancel"), db)
    assert not db.all("timers")[0]


def test_weekday_clarification(clock):
    db, t, out = clock
    api.submit(
        r.event(db, "תזכיר לי ביום ראשון הבא להתקשר לבנק", 1, t.timestamp(), None), db
    )
    api.submit(r.event(db, "09:00", 2, t.timestamp(), None), db)
    row = db.all("timers")[0]
    assert datetime.fromtimestamp(row["due"], s.ZONE).weekday() == 6
    assert r.content(db, row) == "להתקשר לבנק"


def test_weekly_body(clock):
    db, t, out = clock
    assert s.parse("תזכיר לי כל יום שני בשעה 09:00 להתקשר", t)[2] == "0"
    api.submit(
        r.event(db, "remind me every Friday at 09:00", 1, t.timestamp(), None), db
    )
    api.submit(r.event(db, "call bank", 2, t.timestamp(), None), db)
    assert db.all("timers")[0]["rule"] == "4"


def test_briefing(clock, monkeypatch):
    monkeypatch.setenv("GOOGLE_ROLLOUT", "owner")
    from financial_agent import briefings as b
    from financial_agent import workspace

    db, t, out = clock
    assert not b.allowed(db)
    db.put(g.PATH, dict(epoch=0, services=["calendar"], version="mock", subject="one"))
    tomorrow = "2026-12-18"
    items = [
        dict(summary="Day", start=dict(date=tomorrow), end=dict(date="2026-12-19"))
    ]
    for title, start, end in [
        ("Lunch", "11:10", "12:00"),
        ("Run", "09:00", "10:00"),
        ("Meet", "09:30", "11:00"),
    ]:
        items.append(
            dict(
                summary=title,
                start=dict(dateTime=tomorrow + "T" + start),
                end=dict(dateTime=tomorrow + "T" + end),
            )
        )
    monkeypatch.setattr(
        workspace, "call", lambda *args: dict(events=items, nextPageToken="more")
    )
    b.configure(db, "daily", "08:00", t)
    row = db.get(b.PATH)
    assert row["due"] == t.timestamp() + 37800
    b.fire(db, row["due"])
    b.fire(db, row["due"])
    text = out[-1]["text"]
    assert text.index("Run") < text.index("Meet") < text.index("Lunch")
    assert (
        "Overlap" in text
        and "10 min" in text
        and "All day" in text
        and "partial" in text
    )
    assert len(out) == 2 and not db.all("history")
    db.delete(g.PATH)
    b.fire(db, row["due"] + 86400)
    assert len(out) == 2 and not db.get(b.PATH)


def test_stale_briefing(clock, monkeypatch):
    monkeypatch.setenv("GOOGLE_ROLLOUT", "owner")
    from financial_agent import briefings as b
    from financial_agent import workspace

    db, t, out = clock
    db.put(g.PATH, dict(epoch=0, services=["calendar"], version="mock", subject="one"))
    monkeypatch.setattr(workspace, "call", lambda *args: pytest.fail("no stale read"))
    b.configure(db, "daily", "08:00", t)
    b.fire(db, t.timestamp() + 60000)
    assert len(out) == 1


def test_briefing_requires_tap(clock, monkeypatch):
    from financial_agent import briefings as b
    from financial_agent import workspace

    monkeypatch.setenv("GOOGLE_ROLLOUT", "owner")
    db, t, out = clock
    db.put(g.PATH, dict(epoch=0, services=["calendar"], version="mock", subject="one"))
    api.submit(r.event(db, "/briefing 07:30", 10, t.timestamp(), None), db)
    assert not db.get(b.PATH)
    cmd = out[-1]["reply_markup"]["inline_keyboard"][1][0]["callback_data"]
    api.submit(r.event(db, cmd, 11, t.timestamp(), "workdays"), db)
    row = db.get(b.PATH)
    assert row["rule"] == "workdays" and row["clock"] == "07:30"
    assert datetime.fromtimestamp(row["due"], s.ZONE).weekday() == 6
    monkeypatch.setattr(
        workspace, "call", lambda *a: (_ for _ in ()).throw(TimeoutError())
    )
    b.fire(db, row["due"])
    assert "unavailable" in out[-1]["text"] and not db.all("history")
    api.submit(r.event(db, "/briefing off", 12, t.timestamp(), None), db)
    assert not db.get(b.PATH)


def test_empty_day(clock):
    from financial_agent import briefings as b

    assert "No meetings" in b.agenda({"events": []}, False)[0]
    assert "חלקי" in b.agenda({"events": [{}]}, True)[0]


def test_definite_failure_preserves_briefing(clock, monkeypatch):
    import httpx

    from financial_agent import briefings as b
    from financial_agent import workspace

    monkeypatch.setenv("GOOGLE_ROLLOUT", "owner")
    db, t, out = clock
    db.put(g.PATH, dict(epoch=0, services=["calendar"], version="mock", subject="one"))
    monkeypatch.setattr(workspace, "call", lambda *args: dict(events=[]))
    b.configure(db, "daily", "08:00", t)
    row = db.get(b.PATH)

    def failed(*args, **kwargs):
        raise httpx.ConnectError("not sent")

    monkeypatch.setattr(household, "telegram", failed)
    with pytest.raises(httpx.ConnectError):
        b.fire(db, row["due"])
    assert db.get(b.PATH)["version"] == row["version"]


def test_brief_now_is_private_and_independent_of_schedule(clock, monkeypatch):
    from financial_agent import briefings as b
    from financial_agent import workspace

    monkeypatch.setenv("GOOGLE_ROLLOUT", "owner")
    db, t, out = clock
    db.put(g.PATH, dict(epoch=0, services=["calendar"], version="mock", subject="one"))
    calls = []

    def read(db, version, name, args):
        calls.append(name)
        return {"events": []}

    monkeypatch.setattr(workspace, "call", read)

    def run(q, cb=None):
        assert r.private(db, q, {})
        api.submit(r.event(db, q, 100 + len(out), t.timestamp(), cb), db)
        return out[-1]

    for q in (
        "Can you give me today’s morning brief?",
        "Show my morning briefing",
        "/briefing now",
        "תן לי את סיכום הבוקר",
    ):
        assert "17/12/2026" in run(q)["text"]
        assert not db.get(b.PATH)
    assert any("today" in btn["text"].lower() for row in b.controls(db) for btn in row)
    options = run("/briefing")["reply_markup"]["inline_keyboard"]
    cmd = next(
        row[0]["callback_data"] for row in options if "today" in row[0]["text"].lower()
    )
    run(options[1][0]["callback_data"], "setup")
    before = db.get(b.PATH)
    assert "17/12/2026" in run(cmd, "show")["text"]
    assert db.get(b.PATH) == before and before["rule"] == "workdays"
    assert calls == ["list_events"] * 5
    assert not db.all("history")
    db.delete(g.PATH)
    assert "/connect calendar" in run("/briefing now")["text"]
    assert len(calls) == 5


def test_on_demand_brief_rechecks_link(clock, monkeypatch):
    from financial_agent import workspace

    monkeypatch.setenv("GOOGLE_ROLLOUT", "owner")
    db, t, out = clock

    def link(version):
        db.put(
            g.PATH,
            dict(epoch=0, services=["calendar"], version=version, subject=version),
        )

    link("v1")
    pending = r.event(db, "/briefing now", 301, t.timestamp(), None)
    calls = []

    def changed(*args):
        calls.append(True)
        link("v3")
        return {"events": []}

    monkeypatch.setattr(workspace, "call", changed)
    link("v2")
    api.submit(pending, db)
    assert not calls
    api.submit(r.event(db, "/briefing now", 302, t.timestamp(), None), db)
    assert len(calls) == 1
    assert "Good morning" not in str(out)


def test_calendar_omitted_empty_collection():
    from financial_agent import briefings as b

    assert b.agenda({"timeZone": "Asia/Jerusalem"}, False) == ["No meetings today."]
    for data in (
        {"timeZone": "  "},
        {"timeZone": {"x": 1}},
        {},
        {"timeZone": "Asia/Jerusalem", "nextPageToken": "more"},
        {"events": None},
        {"events": "bad"},
    ):
        assert "partial" in b.agenda(data, False)[0]

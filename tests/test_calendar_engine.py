from datetime import datetime as D

import pytest

from financial_agent import calendar_engine as e
from financial_agent.agents.registry import REGISTRY


def test_busy():
    a = D(2027, 1, 3, 10)
    b = D(2027, 1, 3, 11)
    event = dict(
        id="x",
        start=dict(dateTime="2027-01-03T08:00:00Z"),
        end=dict(dateTime=b.isoformat()),
    )
    assert e.busy(dict(events=[event])) == [(a, b)]
    for flags in [
        dict(status="cancelled"),
        dict(responseStatus="declined"),
        dict(transparency="transparent"),
        dict(availability="AVAILABILITY_FREE"),
        dict(attendees=[{"self": True, "responseStatus": "declined"}]),
    ]:
        assert not e.busy(dict(events=[dict(event, **flags)]))
    assert e.busy(dict(events=[dict(event, status="tentative")]))
    assert not e.busy(dict(events=[event]), "x")
    assert e.busy(
        dict(events=[dict(start=dict(date="2027-01-03"), end=dict(date="2027-01-04"))])
    ) == [(a.replace(hour=0), D(2027, 1, 4))]
    for bad in [
        {},
        dict(events=[{}]),
        dict(events=[], nextPageToken="more"),
        dict(events=[dict(event, end=event["start"])]),
        dict(events=[dict(event, recurrence=["RRULE:FREQ=DAILY"])]),
    ]:
        with pytest.raises(ValueError):
            e.busy(bad)
    assert e.busy(dict(timeZone="Asia/Jerusalem")) == []


def test_slot_boundaries():
    a = D(2027, 1, 1, 9)
    b = D(2027, 1, 4, 18)
    assert [
        d.hour
        for d in e.slots(
            a, b, 60, [(D(2027, 1, 3, 9), D(2027, 1, 3, 10))], ("09:00", "13:00")
        )
    ] == [10, 11, 12]
    assert e.slots(a, b, 30, [], None)[0] == a
    assert e.slots(a, b, 30, [], None, []) == []
    assert e.slots(a, b, 30, [], None, [(a, a.replace(hour=10))]) == [
        a,
        a.replace(minute=30),
    ]
    for d in (D(2027, 3, 26, 2), D(2027, 10, 31, 1)):
        with pytest.raises(ValueError):
            e.valid(d)
    with pytest.raises(PermissionError):
        REGISTRY.resolve("calendar", "create_event")
    assert REGISTRY.resolve("calendar", "get_event").name == "calendar"


def test_scope():
    from financial_agent.agents.calendar.context import project

    assert project(
        dict(
            edit={"action": "reply", "body": "secret"},
            items=[dict(kind="message", id="x")],
            selected=dict(kind="event", id="y", extra="secret"),
        )
    ) == dict(selected=dict(kind="event", id="y"))


def test_page_zone():
    item = dict(
        start=dict(dateTime="2027-01-03T09:00"),
        end=dict(dateTime="2027-01-03T10:00"),
        attendees=[{"self": "false", "responseStatus": "declined"}],
    )
    assert e.busy(dict(events=[item], timeZone="America/New_York")) == [
        (D(2027, 1, 3, 16), D(2027, 1, 3, 17))
    ]

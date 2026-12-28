from concurrent.futures import ThreadPoolExecutor

import pytest

from financial_agent import identity as ids
from financial_agent.store import Store


def test_private_registry(tmp_path, monkeypatch):
    root = Store(tmp_path)
    monkeypatch.setenv("CHAT_ID", "11")
    monkeypatch.delenv("MULTI_USER_ENABLED", raising=False)
    assert ids.resolve(root, "11").admin
    assert not ids.resolve(root, "22")
    with pytest.raises(PermissionError):
        ids.invite(root)
    monkeypatch.setenv("MULTI_USER_ENABLED", "1")
    token = ids.invite(root)
    assert token not in str(ids.registry(root))
    with ThreadPoolExecutor(2) as pool:
        results = list(
            pool.map(lambda c: ids.claim(root, c, token, "Demo"), ["22", "33"])
        )
    assert sum(results) == 1
    chat = ["22", "33"][results.index(True)]
    assert ids.resolve(root, chat) is None
    user = ids.resolve(root, chat, pending=True)
    assert not user.admin and "chat=" not in repr(user)
    assert not ids.claim(root, "44", token, "Other")
    token = ids.invite(root)
    monkeypatch.setattr(ids.time, "time", lambda: 10**10)
    assert not ids.claim(root, "44", token, "Other")


def family(root, monkeypatch):
    monkeypatch.setenv("MULTI_USER_ENABLED", "1")
    monkeypatch.setenv("CHAT_ID", "11")
    for chat in ["22", "33"]:
        ids.claim(root, chat, ids.invite(root), "Member")

    def activate(data):
        for u in data["members"].values():
            u.update(status="active", consent=ids.CONSENT)

    ids.edit(root, activate)
    return [ids.member(root, ids.resolve(root, c).uid) for c in ("22", "33")]


def test_three_namespaces(tmp_path, monkeypatch):
    owner = Store(tmp_path)
    a, b = family(owner, monkeypatch)
    for i, db in enumerate([a, b, owner]):
        db.file("reports/same.pdf", bytes([i]))
        db.put("context/turns", {"n": i})
        db.put("memories/same", {"n": i})
        db.put("transactions/same", {"n": i})
    assert owner.object_key("reports/same.pdf") == "personal/reports/same.pdf"
    assert a.object_key("conversations/a") == "members/conversations/" + a.owner + "/a"
    with pytest.raises(ValueError):
        a.file("../personal/reports/same.pdf")
    ids.reset(a, "new")
    ids.reset(a, "new")
    assert ids.session(a) == 1 and a.get("context/turns") == {}
    assert b.get("context/turns") == {"n": 1}
    a.remove("reports/same.pdf")
    for i, db in enumerate([a, b, owner]):
        assert db.all("memories") == db.all("transactions") == [{"n": i}]
        if i:
            assert db.file("reports/same.pdf") == bytes([i])
    with pytest.raises(PermissionError):
        ids.registry(a)


def test_delivery_guards(tmp_path, monkeypatch):
    from financial_agent import agent, api, archive

    root = Store(tmp_path)
    a, b = family(root, monkeypatch)
    targets = []

    class Response:
        status_code = 200

        def raise_for_status(self):
            pass

        def json(self):
            return {"result": {"message_id": 123}}

    def send(url, **kwargs):
        targets.append(
            (url.split("/")[-1], (kwargs.get("data") or kwargs["json"])["chat_id"])
        )
        return Response()

    monkeypatch.setenv("TELEGRAM_TOKEN", "synthetic")
    monkeypatch.setattr(agent.httpx, "post", send)
    for db, chat in [(root, "11"), (a, "22"), (b, "33")]:
        agent.deliver(db, "same", "reply", b"image")
        doc = archive.save(db, "file", "Demo", b"%PDF", "2026-02")
        archive.send(db, "same", doc)
        assert targets[-3:] == [
            (method, chat) for method in ("sendPhoto", "sendMessage", "sendDocument")
        ]
    e = dict(uid=a.owner, session=0, epoch=1, id="event", type="chat", status="pending")
    assert not ids.authorized_event(b, e)
    assert not ids.authorized_event(a, dict(id="legacy", type="chat"))
    a.put("events/event", e)
    ids.edit(root, lambda d: d["members"][a.owner].update(status="suspended"))
    api.process(a, e)
    assert a.get("events/event")["status"] == "discarded"
    with pytest.raises(PermissionError):
        agent.deliver(a, "different", "private")
    assert len(targets) == 9


def test_shared_last_call(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    from financial_agent import allowance

    root = Store(tmp_path)
    a, b = family(root, monkeypatch)
    path = "usage/2026-11"
    root.put(path, dict(calls=399, search=299, usd=3.94))
    with ThreadPoolExecutor(2) as pool:
        winners = list(pool.map(lambda db: allowance.reserve(db, path, True), [a, b]))
    assert sum(w is not None for w in winners) == 1
    assert allowance.reserve(root, path, False) is None
    winner = a if winners[0] else b
    total = allowance.settle(winner, path, 0.002, 2)
    assert total["calls"] == 400 and total["usd"] == 3.942
    assert total["members"][winner.owner]["queries"] == 2
    assert total["members"]["personal"]["calls"] == 399
    assert not a.get(path)

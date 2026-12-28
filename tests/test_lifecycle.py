import importlib.util
import json
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    "daily", Path(__file__).parents[1] / "scripts/lifecycle.py"
)
ops = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ops)


@pytest.fixture(autouse=True)
def isolated_root(tmp_path, monkeypatch):
    monkeypatch.setattr(ops, "ROOT", tmp_path)


@pytest.fixture(params=[False, True])
def oauth_services(request, tmp_path):
    if request.param:
        target = tmp_path / "terraform/workspace.auto.tfvars.json"
        target.parent.mkdir()
        target.write_text(json.dumps({"oauth_image": "verified"}))
        return ["financial-oauth"]
    return []


@pytest.mark.parametrize("start", [True, False])
def test_daily_order(start, monkeypatch, oauth_services):
    calls = []
    monkeypatch.setattr(ops, "releases", lambda enable: calls.append(("cd", enable)))
    monkeypatch.setattr(
        ops,
        "change_resource",
        lambda resource, enable: calls.append((resource, enable)),
    )
    monkeypatch.setattr(
        ops, "change_service", lambda name, enable: calls.append((name, enable))
    )
    ops.transition(start)
    sequence = [*ops.SERVICES, *oauth_services, ops.QUEUE, ops.JOB, "cd"]
    assert calls == [
        (name, start) for name in (sequence if start else reversed(sequence))
    ]


def test_pause_proceeds_after_cloud_error(monkeypatch):
    calls = []
    monkeypatch.setattr(ops, "releases", lambda _: None)

    def change(obj, enabled):
        calls.append(obj)
        if obj == ops.QUEUE:
            raise RuntimeError("queue unavailable")

    monkeypatch.setattr(ops, "change_resource", change)
    monkeypatch.setattr(ops, "change_service", change)
    with pytest.raises(RuntimeError, match="Incomplete pause"):
        ops.transition(False)
    assert all(n in calls for n in ops.SERVICES)


def test_no_duplicate_scaling(monkeypatch):
    monkeypatch.setattr(ops, "scale", lambda name: "manual:0")
    monkeypatch.setattr(ops, "cloud", lambda *args: pytest.fail("already paused"))
    ops.change_service("financial-api", False)


def test_reused_pid_is_never_stopped(tmp_path, monkeypatch):
    monkeypatch.setattr(ops, "STATE", tmp_path)
    (tmp_path / "portal").write_text(json.dumps([999, "earlier"]))
    monkeypatch.setattr(ops, "birth", lambda pid: "new")
    monkeypatch.setattr(ops.os, "killpg", lambda *args: pytest.fail("wrong process"))
    ops.halt("portal")


def test_respect_manually_disabled_releases(tmp_path, monkeypatch):
    monkeypatch.setattr(ops, "REPO", "example/deploy")
    monkeypatch.setattr(ops, "FLAG", tmp_path / "flag")
    monkeypatch.setattr(ops, "release_enabled", lambda: False)
    calls = []

    def run(*args):
        calls.append(args)
        return "0"

    monkeypatch.setattr(ops, "run", run)
    ops.releases(False)
    ops.releases(True)
    assert len(calls) == 1 and calls[0][1] == "api"


def test_dashboard_survives_pause(monkeypatch, oauth_services):
    calls = []
    monkeypatch.setattr(ops, "releases", lambda _: None)
    monkeypatch.setattr(ops, "change_resource", lambda r, _: calls.append(r))
    monkeypatch.setattr(ops, "change_service", lambda n, _: calls.append(n))
    ops.transition(False, keep_portal=True)
    assert calls == [
        ops.JOB,
        ops.QUEUE,
        *oauth_services,
        "financial-api",
        "financial-worker",
    ]


def test_google_service_follows_configuration(tmp_path):
    target = tmp_path / "terraform/workspace.auto.tfvars.json"
    target.parent.mkdir()
    target.write_text("{}")
    assert ops.services() == ops.SERVICES
    target.write_text(json.dumps({"oauth_image": "verified"}))
    assert ops.services()[-1] == "financial-oauth"

import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    "release", Path(__file__).parents[1] / "scripts/ci/release.py"
)
cd = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cd)
IMAGE = "europe-west1-docker.pkg.dev/demo-sandbox/financial/agent@sha256:" + "1" * 64


@pytest.fixture(autouse=True)
def target(monkeypatch):
    monkeypatch.setenv("PROJECT_ID", "demo-sandbox")
    monkeypatch.setenv("GCP_REGION", "europe-west1")


@pytest.fixture
def rollout(monkeypatch):
    traffic = {name: "old" for name in cd.SERVICES}
    history = []

    def cloud(kind, action, name, *args):
        if kind == "revisions":
            return {
                "spec": {"containers": [{"image": IMAGE}]},
                "status": {
                    "conditions": [
                        {"type": "Ready", "status": "True", "reason": "Retired"}
                    ]
                },
            }
        if action == "update-traffic":
            traffic[name] = args[0].split("=")[1]
            history.append((name, traffic[name]))
        return {
            "metadata": {},
            "status": {
                "traffic": [{"percent": 100, "revisionName": traffic[name]}],
                "latestReadyRevisionName": "old",
                "latestCreatedRevisionName": "new",
            },
        }

    monkeypatch.setattr(cd, "cloud", cloud)
    monkeypatch.setattr(cd, "verify", lambda revisions: None)
    return traffic, history


def test_exercise_restores_and_promotes(rollout):
    traffic, history = rollout
    cd.release(IMAGE, True)
    assert [v for _, v in history] == ["new"] * 3 + ["old"] * 3 + ["new"] * 3
    assert set(traffic.values()) == {"new"}


@pytest.mark.parametrize("failure", ["digest", "readiness"])
def test_bad_candidate_does_not_receive_traffic(rollout, monkeypatch, failure):
    cloud = cd.cloud

    def bad_candidate(kind, *args):
        info = cloud(kind, *args)
        if kind == "revisions":
            if failure == "digest":
                info["spec"]["containers"][0]["image"] = "wrong"
            else:
                info["status"]["conditions"][0]["status"] = "False"
        return info

    monkeypatch.setattr(cd, "cloud", bad_candidate)
    with pytest.raises(RuntimeError, match="Unexpected digest|Revision not ready"):
        cd.release(IMAGE)
    assert not rollout[1]


def test_failed_release_restores_all_services(rollout, monkeypatch):
    traffic, history = rollout

    def verify(revisions):
        if "new" in revisions.values():
            raise RuntimeError("failed probe")

    monkeypatch.setattr(cd, "verify", verify)
    with pytest.raises(RuntimeError, match="failed probe"):
        cd.release(IMAGE)
    assert set(traffic.values()) == {"old"}
    assert len(history) == 6


def test_manual_scaling_blocks_deployment(rollout, monkeypatch):
    monkeypatch.setattr(
        cd,
        "describe",
        lambda name: {
            "metadata": {"annotations": {"run.googleapis.com/scalingMode": "manual"}}
        },
    )
    with pytest.raises(RuntimeError, match="paused"):
        cd.release(IMAGE)
    assert not rollout[1]


def test_oauth_release(rollout, monkeypatch):
    traffic, history = rollout
    traffic["financial-oauth"] = "old"
    cloud = cd.cloud

    def configured(kind, action, name, *args):
        data = cloud(kind, action, name, *args)
        if kind == "services" and name == "financial-worker":
            data["spec"] = {
                "template": {
                    "spec": {"containers": [{"env": [{"name": "GOOGLE_URL"}]}]}
                }
            }
        return data

    monkeypatch.setattr(cd, "cloud", configured)
    cd.release(IMAGE)
    assert ("financial-oauth", "new") in history

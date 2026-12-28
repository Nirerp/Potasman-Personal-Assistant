import pytest

from financial_agent import access


def test_configured_region(monkeypatch):
    monkeypatch.setenv("PROJECT_ID", "test-sandbox")
    monkeypatch.setenv("GCP_REGION", "us-central1")
    assert access.location() == "projects/test-sandbox/locations/us-central1"


def test_cloud_controls_require_target(monkeypatch):
    from scripts import lifecycle

    monkeypatch.setattr(lifecycle, "PROJECT", "")
    monkeypatch.setattr(lifecycle, "run", lambda *args: pytest.fail("called cloud"))
    with pytest.raises(RuntimeError, match="PROJECT_ID"):
        lifecycle.cloud("run", "services", "list")

def test_synthetic_search_pairs(monkeypatch):
    from evals import live, research_live

    rows = list(research_live.pairs())
    assert len(rows) == 10
    assert all(
        a == "web-research" and b.startswith("research-") and data["evidence"]
        for a, b, data in rows
    )
    import pytest

    monkeypatch.setenv("CI", "true")
    with pytest.raises(SystemExit):
        live.main()


def test_research_live_reservation(monkeypatch):
    import pytest

    from evals import live

    monkeypatch.setattr(live, "RUN", "research-fd6c8b0-v1")
    for exhausted in (dict(calls=381), dict(usd=3.72)):
        with pytest.raises(ValueError):
            live.reserve(exhausted)
    usage = {"calls": 100, "usd": 1}
    live.reserve(usage)
    assert usage["calls"] == 120 and usage["usd"] == 1.24
    with pytest.raises(ValueError):
        live.reserve(usage)
    live.settle(usage, 0.015)
    assert usage["usd"] == 1.015
    with pytest.raises(ValueError):
        live.reserve(usage)

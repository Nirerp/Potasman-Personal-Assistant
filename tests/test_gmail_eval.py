import pytest

from evals.live import reserve, settle


def test_reserve_eval():
    for usage in ({"calls": 381}, {"usd": 3.72}):
        with pytest.raises(ValueError):
            reserve(usage)
    usage = {"calls": 5, "usd": 0.1}
    reserve(usage)
    assert usage["calls"] == 25 and usage["usd"] == 0.34
    with pytest.raises(ValueError):
        reserve(usage)
    settle(usage, 0.02)
    assert usage["usd"] == usage["members"]["personal"]["usd"] == 0.12
    with pytest.raises(ValueError):
        reserve(usage)

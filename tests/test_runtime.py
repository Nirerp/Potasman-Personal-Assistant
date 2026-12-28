import pytest

from financial_agent import runtime as r


def test_permissions():
    token = r.current.set(r.AgentState())
    try:
        assert [r.authorize("conversation", r.model) for _ in range(4)] == [
            True
        ] * 3 + [False]
        with pytest.raises(PermissionError):
            r.authorize("conversation", r.ledger)
        for i in range(4):
            assert r.invoke("data-interpretation", r.parse, str, i) == str(i)
        with pytest.raises(ValueError):
            r.invoke("data-interpretation", r.parse, str, 5)
    finally:
        r.current.reset(token)
    assert r.finance("כמה הוצאתי?")
    assert r.finance("my expenses")
    assert not r.finance("hello")
    assert all(s.instructions() for s in r.SKILLS.values())

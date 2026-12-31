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


def test_only_model_skills_and_grounding_have_prompts():
    for name, skill in r.SKILLS.items():
        if r.model in skill.tools or name == "research-verify":
            assert skill.instructions()
        else:
            with pytest.raises(ValueError):
                skill.instructions()
    assert r.SKILLS["google-calendar"].tools == (r.workspace,)

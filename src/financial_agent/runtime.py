"""Allowlisted runtime capabilities. Prompt text never grants permissions."""

import re
import time
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, TypeVar

from . import observe


@dataclass(frozen=True)
class ToolSpec:
    name: str
    scope: str


@dataclass(frozen=True)
class SkillSpec:
    name: str
    tools: tuple[ToolSpec, ...]

    @property
    def has_prompt(self) -> bool:
        return model in self.tools or self.name == "research-verify"

    def instructions(self) -> str:
        if not self.has_prompt:
            raise ValueError("Deterministic tool has no model prompt")
        return (
            (Path(__file__).with_name("skills") / self.name / "SKILL.md")
            .read_text()
            .split("---\n", 2)[2]
            .strip()
        )


@dataclass
class AgentState:
    models: int = 0
    merchant_attempts: int = 0
    tools: int = 0


MODEL_LIMIT = 3
TOOL_LIMIT = 4
current: ContextVar[AgentState | None] = ContextVar("request", default=None)
model = ToolSpec("model", "filtered")
search = ToolSpec("google", "public")
ledger = ToolSpec("summary", "private")
render = ToolSpec("render", "local")
archive = ToolSpec("documents", "owner")
memory = ToolSpec("memory", "owner")
workspace = ToolSpec("workspace", "delegated")
parse = ToolSpec("parse", "local")
SKILLS = {
    name: SkillSpec(name, tools)
    for name, tools in {
        "calendar-intent": (model,),
        "calendar-agenda": (model,),
        "calendar-availability": (model,),
        "calendar-schedule": (model,),
        "calendar-recurrence": (model,),
        "calendar-rsvp": (model,),
        "google-action": (model,),
        "google-summary": (model,),
        "gmail-intent": (model,),
        "gmail-summary": (model,),
        "gmail-compose": (model,),
        "gmail-reply": (model,),
        "gmail-search": (model,),
        "google-gmail": (workspace,),
        "google-calendar": (workspace,),
        "spreadsheet-analysis": (parse, render),
        "import-confirmation": (parse, ledger),
        "conversation": (model,),
        "intent-recognition": (model,),
        "finance-intent": (model,),
        "finance-comparison": (ledger,),
        "finance-budget": (ledger,),
        "finance-categorization": (ledger,),
        "finance-installments": (ledger,),
        "merchant-clarification": (ledger,),
        "financial-analysis": (model, ledger),
        "financial-insights": (model,),
        "merchant-research": (model, search),
        "research-intent": (),
        "research-search": (model, search),
        "research-compare": (model, search),
        "research-local": (model, search),
        "research-verify": (),
        "web-research": (model, search),
        "pdf-generation": (model, render),
        "data-visualization": (render,),
        "data-interpretation": (parse,),
        "personal-memory": (model, memory),
        "document-archive": (archive,),
        "briefing": tuple(
            ToolSpec(name, "private")
            for name in ("configure_briefing", "morning_briefing", "calendar_conflicts")
        ),
        "reminders": tuple(
            ToolSpec(n + "_reminder" + ("s" if n == "list" else ""), "private")
            for n in ("create", "list", "update", "cancel", "snooze")
        ),
    }.items()
}
ALIASES = {"research": "merchant-research", "insights": "financial-insights"}


def authorize(skill: str, tool: ToolSpec) -> bool:
    if tool not in SKILLS[skill].tools:
        raise PermissionError(skill)
    state = current.get()
    if state is None:
        return True
    if tool == model:
        state.models += 1
        return state.models <= MODEL_LIMIT
    state.tools += 1
    return state.tools <= TOOL_LIMIT


T = TypeVar("T")


def require(skill: str, name: str) -> None:
    if not authorize(skill, ToolSpec(name, "private")):
        raise PermissionError


def invoke(skill: str, tool: ToolSpec, action: Callable[..., T], *args, **kwargs) -> T:
    if not authorize(skill, tool):
        raise ValueError("tool budget")
    from . import history

    with observe.stage("skill.invoke", skill=skill):
        start = time.monotonic()
        result = action(*args, **kwargs)
        history.tool_result(skill, tool.name, tool.scope, start, result)
        return result


def finance(q: str) -> bool:
    return bool(
        re.search(
            r"/report\b|\b(expenses?|spending|spent|spend|my purchases|my transactions)\b|דוח הוצאות|דו״ח הוצאות|הוצאות|הוצאתי|בזבזתי|שילמתי",
            q.lower(),
        )
    )

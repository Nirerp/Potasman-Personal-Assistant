from .contracts import AgentSpec

GMAIL = AgentSpec(
    name="gmail",
    version="v1",
    tools=frozenset(
        "search_threads get_thread get_message get_draft list_drafts list_labels".split()
    ),
    proposals=frozenset(
        "create_draft update_draft send_message reply forward label_message unlabel_message trash_message".split()
    ),
    skills=frozenset(
        "gmail-intent gmail-search gmail-summary gmail-compose gmail-reply".split()
    ),
)


class AgentRegistry:
    def __init__(self, *specs: AgentSpec):
        self._specs = {s.name: s for s in specs}
        if len(self._specs) != len(specs) or any(s.tools & s.proposals for s in specs):
            raise ValueError("Duplicate agent or executable write")

    def resolve(self, name: str, tool: str) -> AgentSpec:
        spec = self._specs.get(name)
        if not spec or tool not in spec.tools:
            raise PermissionError("Agent tool denied")
        return spec


CALENDAR = AgentSpec(
    name="calendar",
    version="v1",
    tools=frozenset({"list_events", "get_event", "suggest_time"}),
    proposals=frozenset(
        {"create_event", "update_event", "respond_to_event", "delete_event"}
    ),
    skills=frozenset(
        "calendar-" + k
        for k in ("intent", "agenda", "availability", "schedule", "recurrence", "rsvp")
    ),
)
FINANCE = AgentSpec(
    name="finance",
    version="v1",
    tools=frozenset(
        {
            "summary",
            "comparison",
            "installments",
            "merchant",
            "recurring",
            "pending",
            "budgets",
        }
    ),
    proposals=frozenset({"set_budget", "categorize", "remember"}),
    skills=frozenset(
        {
            "financial-analysis",
            "merchant-research",
            "finance-intent",
            "finance-comparison",
            "finance-budget",
            "finance-categorization",
            "finance-installments",
            "merchant-clarification",
        }
    ),
)
RESEARCH = AgentSpec(
    name="research",
    version="v1",
    tools=frozenset({"google"}),
    proposals=frozenset(),
    skills=frozenset(
        "research-" + n for n in ("intent", "search", "local", "compare", "verify")
    ),
)
REGISTRY = AgentRegistry(GMAIL, CALENDAR, FINANCE, RESEARCH)

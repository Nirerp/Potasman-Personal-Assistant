# Potasman skill research and provenance

These are research references. Potasman uses original bilingual prompts and its own authorization code. No upstream CLI, executable, prompt or third-party credential is packaged. Recheck the license and review changes before reusing source material.

| Domain | Reviewed source and repository license | Decision |
|---|---|---|
| Evaluation | [LangChain evaluation engineering](https://github.com/langchain-ai/langchain-skills/tree/0bcf6cae1656b34312d653cbed319982fee79e46/config/skills/eval-engineering) (MIT) | Retain local synthetic cases and blind review. Skip Harbor infrastructure. |
| Supervisor | [LangGraph subgraphs](https://docs.langchain.com/oss/python/langgraph/use-subgraphs) | Invoke a stateless graph from the existing private gateway. |
| Gmail | Google Workspace CLI [triage](https://github.com/googleworkspace/cli/tree/a03c82b813732736e64d62910fd98f48b01a40c7/skills/gws-gmail-triage) and [reply](https://github.com/googleworkspace/cli/tree/a03c82b813732736e64d62910fd98f48b01a40c7/skills/gws-gmail-reply) (Apache-2.0) | Keep delegated MCP. Enforce individual preview and approval in Python. |
| Calendar | [Agenda](https://github.com/googleworkspace/cli/tree/a03c82b813732736e64d62910fd98f48b01a40c7/skills/gws-calendar-agenda) (Apache-2.0) | Primary-calendar specialist with Jerusalem dates and Sunday–Thursday workdays. |
| Finance | [Reconciliation](https://github.com/anthropics/knowledge-work-plugins/tree/cda82fc853026cda5cfac488ea6d931cf5c89859/finance/skills/reconciliation) (Apache-2.0), [budget planner](https://github.com/JayRHa/agent-skills/tree/090f63b7598402117263a52e55f7d0cd3b1404a9/personal-budget-planner) (MIT) | Preserve deterministic agorot calculations, card settlements and Israeli statement controls. |
| Research | [Web research](https://github.com/DougTrajano/pydantic-ai-skills/tree/d56e30f0ae5bd0eacaaacdc6b2ae35b380fe4c46/examples/skills/web-research) (MIT) | Preserve grounding validation and public-only queries. |
| Conversation | [Session memory](https://github.com/jgh0sh/memory-skill/tree/1f57e921d4ca01858f9ae8d5da758faa209a2f40/memory) (no repository license detected) | Do not copy. Keep selective and consented memory retrieval. |


### Calendar v1

Original bilingual Calendar prompts follow the Apache-2.0 Google Workspace CLI [agenda](https://github.com/googleworkspace/cli/tree/main/skills/gws-calendar-agenda), [insert](https://github.com/googleworkspace/cli/tree/main/skills/gws-calendar-insert) and [reschedule](https://github.com/googleworkspace/cli/tree/main/skills/recipe-reschedule-meeting) workflows. Potasman uses delegated MCP on the primary calendar, with local date checks and no CLI credentials. Run the offline Calendar scenarios with `make eval-calendar`. The baseline and read modes each completed 120 synthetic checks. These checks mock model decisions.

Calendar v1 scheduling, recurrence and RSVP follow the same sources above. The full suite passes 120 synthetic scenarios.

### Finance evaluation v1
Use the reconciliation and budget planner references above and [variance analysis](https://github.com/anthropics/knowledge-work-plugins/tree/main/finance/skills/variance-analysis) (Apache-2.0) for exception and difference checks. [Actual Budget rules](https://actualbudget.org/docs/budgeting/rules/) and [import behavior](https://actualbudget.org/docs/transactions/importing/) inform personal rule and duplicate tests. No external code or prompts imported. The synthetic 8381c67 reference passes 140/180, with 40 expected gaps for immediate budget and category writes. These are deterministic checks, not a model benchmark.

### Public Research v1
Original bilingual prompts use question decomposition and stopping criteria from [Web Research](https://github.com/DougTrajano/pydantic-ai-skills/tree/main/examples/skills/web-research) (MIT) and intent selection from [Search Strategy](https://github.com/anthropics/knowledge-work-plugins/tree/main/enterprise-search/skills/search-strategy) (Apache-2.0) as design references. No upstream code, CLI or provider credentials are installed. Only search, local and compare have public search permission. Intent and verification provide instructions only.

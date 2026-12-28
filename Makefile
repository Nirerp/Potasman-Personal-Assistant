.DEFAULT_GOAL := help
.NOTPARALLEL:
.PHONY: help start stop stop-all dashboard status cloud-start portal dev local-stop test

help:
	@echo 'make start        Resume production and open a localhost portal proxy'
	@echo 'make stop         Pause the assistant and leave the dashboard available'
	@echo 'make stop-all    Also pause the dashboard'
	@echo 'make dashboard   Open the private dashboard'
	@echo 'make status       Verify production, release and local process state'
	@echo 'make cloud-start  Resume production without the proxy'
	@echo 'make portal       Start the production proxy on 127.0.0.1:8800'
	@echo 'make dev          Start a separate SQLite sandbox on 127.0.0.1:8080'
	@echo 'make local-stop   Stop managed local processes only'
	@echo 'make test         Run the offline test suite'
	@echo 'make diagnose     Inspect recent logs and spans (also make errors or make traces)'

start stop stop-all dashboard status cloud-start portal dev local-stop:
	@python3 scripts/lifecycle.py $@

test:
	uv run --frozen pytest -q

.PHONY: diagnose errors traces
export SINCE AT TRACE JSON
diagnose errors traces:
	@uv run --frozen python scripts/diagnose.py $@

.PHONY: eval eval-gmail eval-report eval-gmail-live
eval: eval-gmail eval-calendar eval-finance eval-research
eval-gmail:
	uv run --frozen python -m evals.runner
	EVAL_MODE=reads uv run --frozen python -m evals.runner
	EVAL_MODE=full uv run --frozen python -m evals.runner
eval-report:
	uv run --frozen python -m evals.runner --report
	uv run --frozen python -m evals.calendar --report
	uv run --frozen python -m evals.finance --report
	uv run --frozen python -m evals.research --report
eval-gmail-live:
	uv run --frozen python -m evals.live --confirm-billed

.PHONY: eval-calendar
eval-calendar:
	uv run --frozen python -m evals.calendar

.PHONY: eval-calendar-live
eval-calendar-live:
	uv run --frozen python -m evals.calendar_live --confirm-billed

.PHONY: eval-finance
eval-finance:
	uv run --frozen python -m evals.finance

.PHONY: eval-finance-live
eval-finance-live:
	uv run --frozen python -m evals.finance_live --confirm-billed

.PHONY: eval-research
eval-research:
	uv run --frozen python -m evals.research

.PHONY: eval-research-live
eval-research-live:
	uv run --frozen python -m evals.research_live --confirm-billed

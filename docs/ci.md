# Contributing checks

Run from the project root on Linux using the [README prerequisites](../README.md#quick-start).

```bash
uv sync --frozen
uv lock --check
uv run --frozen ruff check --select E4,E7,E9,F,I src tests scripts evals
uv run --frozen ruff format --check src tests scripts evals
uv run --frozen bandit -q -ll -r src scripts evals
uv run --frozen python scripts/ci/skills.py
uv run --frozen pytest -q --cov=financial_agent --cov-fail-under=78.27
make eval
make eval-report
terraform -chdir=terraform fmt -check -recursive
terraform -chdir=terraform init -backend=false -lockfile=readonly
terraform -chdir=terraform validate
terraform -chdir=terraform test
(cd frontend && npm ci && npm audit --audit-level=high && npm run check && npm test && npm run build && npx playwright install chromium && npm run e2e)
docker build -t financial:test .
bash scripts/ci/smoke.sh financial:test
git diff --check
```

The [CI workflow](../.github/workflows/ci.yml) also scans secrets and infrastructure. Keep fork jobs read-only. Use synthetic fixtures only. Baseline labels refer to frozen synthetic reference sets shipped here. No other Git history is needed. Offline evaluation measures control flow, not real model accuracy. Live evaluation targets invoke paid services and are excluded from CI. Never run them without the operator's explicit budget approval.

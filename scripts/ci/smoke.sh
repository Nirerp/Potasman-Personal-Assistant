#!/usr/bin/env bash
set -euo pipefail
image=${1:?image required}
docker run --rm --network none "$image" .venv/bin/python -c 'from pathlib import Path; import financial_agent.agent, financial_agent.charts, litellm, weasyprint, openpyxl; assert all(Path(m.__cached__).is_file() for m in (financial_agent.agent, litellm)), "Missing precompiled worker modules"'
docker run --rm --network none "$image" .venv/bin/python -c 'from pathlib import Path; p=Path("src/financial_agent/nexus"); assert "/nexus-assets/" in (p/"index.html").read_text() and list((p/"nexus-assets").glob("*.js")) and not list(p.rglob("demo*.js"))'
for role in api portal worker oauth; do
  id=$(docker run -d --network none -e ROLE="$role" -e PROJECT_ID=synthetic "$image")
  trap 'docker rm -f "$id" >/dev/null' EXIT
  timeout 60 bash -c 'until docker exec "$1" .venv/bin/python -c "import urllib.request; assert urllib.request.urlopen(\"http://127.0.0.1:8080/health\").status==200" 2>/dev/null; do sleep 1; done' _ "$id"
  docker rm -f "$id" >/dev/null
  trap - EXIT
done

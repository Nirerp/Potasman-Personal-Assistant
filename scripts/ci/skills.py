"""Validate repository skill contracts without calling any models."""

from pathlib import Path

import yaml

from financial_agent.runtime import SKILLS

prompts = {name: skill for name, skill in SKILLS.items() if skill.has_prompt}

runtime = Path("src/financial_agent/skills")
if {p.parent.name for p in runtime.glob("*/SKILL.md")} != set(prompts):
    raise SystemExit("Runtime skill registry mismatch")
for name, skill in prompts.items():
    header = yaml.safe_load(
        (runtime / name / "SKILL.md").read_text().split("---", 2)[1]
    )
    if (
        header.get("name") != name
        or not header.get("description")
        or not skill.instructions()
    ):
        raise SystemExit(f"Invalid skill {name}")

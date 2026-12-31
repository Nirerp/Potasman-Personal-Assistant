import json
import os
import re

from . import allowance, observe, runtime
from .ledger import CATS, category
from .store import key, now


def safe(text):
    text = re.sub(r"https?://\S+|\S+@\S+|[\d][\d .+-]{4,}\d", "[redacted]", text)
    return re.sub(r"\d+", "[number]", text)[:250]


def budget(usage):
    return int(
        100
        * max(
            usage["calls"] / allowance.CALL_LIMIT,
            usage["usd"] / allowance.USD_LIMIT,
            allowance.search_usage(usage) / allowance.QUERY_LIMIT,
        )
    )


def finance_intent(result: object) -> dict:
    """Accept a single validated filter only, including a singleton JSON envelope."""
    if isinstance(result, list) and len(result) == 1:
        result = result[0]
    if (
        isinstance(result, dict)
        and set(result) == {"category", "period"}
        and isinstance(result["category"], str)
        and result["category"] in CATS
        and result["period"] in ("current", "previous")
    ):
        return result
    return {}


def ask(db, role, value, *, retry=False):
    public = role in ("research-local", "research-search", "research-compare")

    def unavailable(code):
        return (
            {"failure": code}
            if public or role in ("web-research", "merchant-research")
            else {}
        )

    if os.getenv("AI_ENABLED") != "1":
        observe.emit("model.call", "skipped", code="MODEL_DISABLED")
        return unavailable("MODEL_DISABLED")
    private = role in ("google-action", "google-summary") or role.startswith(
        ("gmail-", "calendar-")
    )
    if private:
        from .google_link import link

        if role.startswith("gmail-"):
            from .agents.gmail.context import active

            if session := active.get(None):
                session.verify()
        if not link(db).get("ai"):
            return {}
    skill = runtime.ALIASES.get(role, role)
    if not runtime.authorize(skill, runtime.model):
        observe.emit("model.call", "skipped", code="TOOL_LIMIT")
        return unavailable("TOOL_LIMIT")
    research = public or role in ("research", "web-research", "merchant-research")
    if research and not runtime.authorize(skill, runtime.search):
        observe.emit("model.call", "skipped", code="TOOL_LIMIT")
        return unavailable("TOOL_LIMIT")
    k = "usage/" + str(now().date())[:7]
    prior = allowance.reserve(db, k, research, public=public)
    if prior is None:
        observe.emit("model.call", "fallback", code="MODEL_BUDGET_EXHAUSTED")
        return unavailable("MODEL_BUDGET_EXHAUSTED")
    previous = budget(prior)
    cost = 0.0
    count = None
    response_received = False
    try:
        with observe.stage("model.setup", skill=skill):
            import litellm

        litellm.suppress_debug_info = True
        litellm.turn_off_message_logging = True
        observe.silence_dependencies()

        instructions = runtime.SKILLS[skill].instructions()
        if role == "web-research":
            instructions += " Use Google Search. Return up to three concise verified results in the question language. Use grounding citations without writing URLs."
            if retry:
                instructions += " Focus on one official source. Give only the single best matching result with the requested date and place."
        forecast = False
        if role == "research-local" and not retry:
            from .agents.research.context import forecast_only

            forecast = forecast_only(value)
        max_tokens = 2048 if public or role == "web-research" else 600
        if forecast:
            max_tokens = 1024
            instructions += " Give a concise grounded forecast for the requested place and time. Use Celsius unless asked otherwise. Omit unrelated advice."
        if public:
            instructions += "\n" + runtime.SKILLS["research-verify"].instructions()
            if retry:
                instructions += " Give one short independently supported match from an authoritative source. Preserve all constraints."
        if skill in ("financial-analysis", "merchant-research", "finance-intent"):
            instructions += " Allowed categories " + ",".join(CATS)
        model = os.getenv(
            "MODEL_" + role.upper().replace("-", "_"), "vertex_ai/gemini-3.5-flash-lite"
        )
        if private:
            model = "vertex_ai/gemini-3.5-flash-lite"
        options = {}
        if model.startswith("vertex_ai/"):
            options.update(
                vertex_project=os.environ["PROJECT_ID"],
                vertex_location="global",
                reasoning_effort="medium" if research and not forecast else "low",
            )
        if research:
            options["tools"] = [{"googleSearch": {}}]
        else:
            options["response_format"] = {"type": "json_object"}
        with observe.stage(
            "model.call",
            skill=skill,
            provider=model.partition("/")[0],
            model=model.partition("/")[2]
            if model.partition("/")[2] == "gemini-3.5-flash-lite"
            else "other",
        ):
            from . import history

            if not private:
                history.model_request(
                    skill,
                    value,
                    max_tokens,
                    retry,
                )
            res = litellm.completion(
                model=model,
                messages=[
                    dict(role="system", content=instructions),
                    dict(role="user", content=value),
                ],
                max_tokens=max_tokens,
                timeout=20 if retry else 40 if research else 12,
                num_retries=0,
                **options,
            )
        response_received = True
        meta = res._hidden_params
        tokens = getattr(res, "usage", None)
        observe.emit(
            "model.usage",
            skill=skill,
            cost_microusd=round(float(meta.get("response_cost") or 0.01) * 1000000),
            prompt_tokens=getattr(tokens, "prompt_tokens", None),
            completion_tokens=getattr(tokens, "completion_tokens", None),
        )
        cost = float(meta.get("response_cost") or allowance.ESTIMATE)
        answer = res.choices[0].message.content
        finish = getattr(res.choices[0], "finish_reason", None)
        if finish not in ("stop", "length"):
            finish = "blocked" if finish in ("content_filter", "safety") else "other"
        label = (
            re.search(r"(?im)^CATEGORY=([a-z]+)\s*$", answer)
            if role in ("research", "merchant-research") and isinstance(answer, str)
            else None
        )
        if not private:
            history.model_response(skill, answer, finish)
        if research:
            records = meta.get("vertex_ai_grounding_metadata") or []
            if isinstance(records, dict):
                records = [records]
            records = (
                [r for r in records if isinstance(r, dict)]
                if isinstance(records, list)
                else []
            )
            count = sum(
                len(queries)
                for record in records
                if isinstance(queries := record.get("webSearchQueries"), list)
            )
            if public:
                observe.emit(
                    "research.grounding",
                    count=count,
                    skill=skill,
                    cost_microusd=round(
                        allowance.QUERY_PRICE * (count or allowance.QUERY_HOLD) * 1e6
                    ),
                )
                from .agents.research.verify import validate

                with observe.stage("research.validate", skill="research-verify"):
                    return dict(
                        validate(records, answer, finish, now().date(), value),
                        finish=finish,
                    )
            if role == "web-research":
                from .web import evidence

                return dict(
                    evidence(records, answer, diagnostic=True, finish=finish),
                    finish=finish,
                )
        if role == "merchant-research":
            from .ledger import norm

            if (
                not label
                or finish != "stop"
                or len(re.findall(r"(?im)^CATEGORY=", answer)) != 1
                or answer[label.end() :].strip()
            ):
                return {"searched": bool(count)}
            sources = []
            for rec in records:
                chunks = rec.get("groundingChunks") or []
                for support in rec.get("groundingSupports") or []:
                    text = norm(support.get("segment", {}).get("text", ""))
                    if f" {value} " not in f" {text} ":
                        continue
                    for idx in support.get("groundingChunkIndices", []):
                        if type(idx) is int and 0 <= idx < len(chunks):
                            url = chunks[idx].get("web", {}).get("uri", "")
                            if url.startswith("https://"):
                                sources.append(url)
            return {
                "searched": bool(count),
                "sources": sources[:3],
                "category": label[1].lower(),
            }
        result = (
            {"category": label[1].lower()}
            if label
            else json.loads(
                res.choices[0]
                .message.content.strip()
                .removeprefix("```json")
                .removeprefix("```")
                .removesuffix("```")
            )
        )
        if research:
            urls = [
                c["web"]["uri"]
                for rec in records
                for c in rec.get("groundingChunks", [])
                if str(c.get("web", {}).get("uri", "")).startswith("https://")
            ]
            if not urls:
                return {}
            result["sources"] = urls[:3]
        if role == "finance-intent":
            return finance_intent(result)
        if not isinstance(result, dict):
            observe.emit("model.call", "failed", code="MODEL_INVALID_RESPONSE")
            return {}
        return result
    except Exception as exc:
        observe.emit(
            "model.call",
            "failed" if response_received else "fallback",
            code="MODEL_INVALID_RESPONSE"
            if response_received
            else "MODEL_TIMEOUT"
            if "timeout" in type(exc).__name__.lower()
            else "MODEL_UNAVAILABLE",
            exc=exc,
        )
        db.put("errors/" + key(now()), {"role": role, "error": "model unavailable"})
        return unavailable(
            "MODEL_INVALID_RESPONSE" if response_received else "MODEL_UNAVAILABLE"
        )
    finally:
        current = budget(allowance.settle(db, k, cost, count, public=public))
        for level in (80, 100):
            if previous < level <= current:
                observe.emit("model.budget", budget_percent=level)


def suggest(db, row, approved=False):
    name = row["name"]
    if not re.fullmatch(r"[a-zא-ת ]{3,60}", name) or re.search(
        r"ביט|העברה|paybox|bit\b", name
    ):
        return
    cache = "cache/" + key(name)
    info = db.get(cache)
    if not info:
        # Only explicitly approved public names are eligible for external lookup.
        if not approved and name not in os.getenv("PUBLIC_MERCHANTS", "").split(","):
            return
        info = ask(db, "research", name)
        if not isinstance(info.get("category"), str) or info["category"] not in CATS:
            return
        db.put(
            cache,
            dict(
                category=info["category"], sources=info["sources"], at=now().isoformat()
            ),
        )
    row["suggestion"] = info["category"]


def interpret(db, q):
    info = ask(db, "financial-analysis", safe(q))
    cat = info.get("category")
    return (cat if isinstance(cat, str) and cat in CATS else category(q)), info.get(
        "period"
    ) == "previous"

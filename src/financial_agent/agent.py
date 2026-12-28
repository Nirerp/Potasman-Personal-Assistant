import os
import re
from datetime import date, timedelta

import httpx

from . import archive, history, identity, observe
from .intelligence import ask, interpret, suggest
from .ledger import CATS, active, category, ingest, money, summary
from .reports import describe, render
from .store import key, now


def deliver(
    db, ident, text, image=None, proactive=False, ephemeral=False, buttons=None
):
    k = "messages/" + key(ident)
    if db.get(k, {}).get("sent"):
        return
    # Telegram uses the first strong character to choose paragraph direction.
    text = "\n".join(
        (
            "\u200f"
            if re.search("[א-ת]", line) and not line.startswith(("/", "\u200f"))
            else ""
        )
        + line
        for line in text.split("\n")
    )
    if proactive and identity.enabled() and not identity.preferences(db)["notify"]:
        return
    msg = dict(id=ident, text=text, sent=False)
    if db.context:
        msg["epoch"] = db.context.epoch
    if buttons and proactive:
        msg["buttons"] = buttons
    if proactive and not 8 <= now().hour < 22:
        db.put(k, msg)
        observe.mark("pending")
        return
    token = os.getenv("TELEGRAM_TOKEN")
    if token:
        url = "https://api.telegram.org/bot" + token + "/"
        if image:
            with observe.stage(
                "telegram.photo", "TELEGRAM_DELIVERY_FAILED"
            ) as send_info:
                photo = httpx.post(
                    url + "sendPhoto",
                    data={"chat_id": identity.recipient(db)},
                    files={"photo": ("chart.png", image, "image/png")},
                    timeout=20,
                )
                send_info["status"] = getattr(photo, "status_code", None)
                photo.raise_for_status()
        with observe.stage("telegram.message", "TELEGRAM_DELIVERY_FAILED") as send_info:
            res = httpx.post(
                url + "sendMessage",
                json={
                    "chat_id": identity.recipient(db),
                    "text": text[:4000],
                    **(
                        {"reply_markup": {"inline_keyboard": buttons}}
                        if buttons
                        else {}
                    ),
                },
                timeout=15,
            )
            send_info["status"] = getattr(res, "status_code", None)
            res.raise_for_status()
        msg["telegram"] = res.json()["result"]["message_id"]
    elif db.cloud and ephemeral:
        raise RuntimeError("Telegram unavailable")
    elif db.cloud:
        db.put(k, msg)
        return
    history.delivered(text, msg.get("telegram"))
    if ephemeral or db.context:
        msg["text"] = ""
    msg["sent"] = True
    db.put(k, msg)


@observe.measured("report")
def report(db, event):
    rid = event["id"]
    existing = db.get("documents/" + rid)
    if existing:
        archive.send(db, rid, existing)
        s = db.get("reports/" + rid)
        deliver(db, rid, describe(s), db.file("reports/" + rid + ".png"))
        return s
    q = event.get("question", "").lower()
    today = now().date()
    end = today
    start = today.replace(day=1)
    cat = event.get("category") or category(q)
    prior = bool(re.search("last month|previous month|חודש שעבר|חודש הקודם", q))
    if (
        q
        and not event.get("interactive")
        and cat == "unknown"
        and not re.search("report|דוח|הוצאות|expenses|spending", q)
    ):
        cat, model_prior = interpret(db, q)
        prior = prior or model_prior
    if re.search("compare|השוו|תשוו|לעומת", q):
        prior = False
    if prior:
        end = start - timedelta(days=1)
        start = end.replace(day=1)
    if "today" in q or "היום בלבד" in q:
        start = end
    dates = re.findall(r"\d{4}-\d\d-\d\d", q)
    if dates:
        start = date.fromisoformat(dates[0])
        end = date.fromisoformat(dates[-1]) if len(dates) > 1 else today
    for field in ("start", "end"):
        if event.get(field):
            if field == "start":
                start = date.fromisoformat(event[field])
            else:
                end = date.fromisoformat(event[field])
    if end < start:
        raise ValueError
    from . import runtime

    s = runtime.invoke(
        "finance-comparison" if event.get("compare_scope") else "financial-analysis",
        runtime.ledger,
        summary,
        db,
        start,
        end,
        None if cat == "unknown" else cat,
        **{
            k: event[k]
            for k in ("merchant_filter", "purchase_basis", "variance")
            if event.get(k)
        },
    )
    if event.get("interactive") and not re.search(r"\breport\b|pdf|דוח|דו״ח|מסמך", q):
        return s
    db.put("reports/" + rid, s)
    image, data = render(s)
    db.file("reports/" + rid + ".png", image)
    doc = archive.save(db, rid, s["start"] + " – " + s["end"], data, s["start"][:7])
    english = bool(q) and not re.search("[א-ת]", q)
    text = describe(s, english)
    if not english and s["count"]:
        note = ask(db, "insights", str(s["amounts"])).get("summary")
        if isinstance(note, str) and not re.search(r"\d|https?", note):
            text += "\n" + note[:200]
    if not db.context and os.getenv("PORTAL_URL"):
        text += (
            "\nPDF available in the private portal"
            if english
            else "\nקובץ PDF זמין באזור האישי"
        )
    archive.send(db, rid, doc)
    deliver(db, rid, text, image)
    return s


def clarify(db, r):
    if (
        r["category"] != "unknown"
        or r["state"] in ("duplicate", "review")
        or r.get("kind", "expense") != "expense"
    ):
        return
    from .agents.finance import merchants, mode

    if mode(db) == "full":
        return merchants.ask(db, r)
    suggest(db, r)
    code = r["id"][:10]
    db.put("questions/" + code, {"id": r["id"], "open": True})
    hint = CATS.get(r.get("suggestion"), "")
    amount = (
        money(r["amount"])
        if r["currency"] == "ILS"
        else f"{r['amount'] / 100} {r['currency']}"
    )
    deliver(
        db,
        "ask-" + code,
        f"{r['merchant']} · {amount}\nמה הייתה מטרת הקנייה? {hint}\nאפשר לענות להודעה או לשלוח {code} דלק. להוספת כלל קבוע הוסיפו ״תמיד״. לחיפוש שם עסק ציבורי שלחו {code} /search",
        proactive=True,
    )


def goals(db):
    today = now().date()
    s = summary(db, today.replace(day=1), today)
    for g in db.all("goals"):
        c = g["category"]
        a = s["amounts"].get(c, 0)
        for t in (80, 100):
            if a * 100 >= g["limit"] * t:
                deliver(
                    db,
                    f"{today:%Y-%m}-{c}-{t}",
                    f"{CATS[c]} · הגעת לסף {t}% מהתקציב · {money(a)}",
                    proactive=True,
                )


@observe.measured("chat")
def chat(db, e):
    q = e["question"].lower().strip()
    reply = e.get("reply")
    original = (
        next((m["id"] for m in db.all("messages") if m.get("telegram") == reply), None)
        if reply
        else None
    )
    from .agents.finance import controls

    if q.startswith("/city "):
        from .agents.research.context import choose

        if e.get("callback"):
            archive.acknowledge(e["callback"])
        return deliver(db, e["id"], choose(db, e), ephemeral=True)
    if controls.handle(db, e, q, original):
        return
    if original and re.match(r"^\d+\s", q):
        refs = db.get("preview_labels/" + original, {}).get("hashes", [])
        if refs:
            rules = {}
            for part in re.split(r"[,\n]+", q):
                match = re.fullmatch(r"(\d+)\s+(.+)", part.strip())
                c = category(match[2]) if match else "unknown"
                if not match or not 1 <= int(match[1]) <= len(refs) or c == "unknown":
                    return deliver(
                        db,
                        e["id"],
                        "לא נשמרו שינויים. בחרו מספר וקטגוריה, למשל 1 דלק\n"
                        + " · ".join(v for k, v in CATS.items() if k != "unknown"),
                    )
                rules["rules/" + refs[int(match[1]) - 1]] = {"category": c}
            if controls.mode(db) == "full":
                names = db.get("preview_labels/" + original, {}).get("names", [])
                labels = [
                    (
                        names[refs.index(k[6:])]
                        if len(names) == len(refs)
                        else "#" + str(refs.index(k[6:]) + 1)
                    )
                    + " → "
                    + CATS[v["category"]]
                    for k, v in rules.items()
                ]
                return controls.prepare(
                    db,
                    e,
                    "remember",
                    rules,
                    "כללים לרכישות עתידיות\n" + "\n".join(labels),
                    he=True,
                )
            if not controls.legacy_write(db):
                return deliver(db, e["id"], controls.STALE)
            db.commit(rules)
            return deliver(
                db,
                e["id"],
                "נשמרו כללים לניתוחים הבאים · "
                + " · ".join(CATS[r["category"]] for r in rules.values())
                + "\nהשיבו שוב לקובץ עם /analyze",
            )
    code = original[4:] if original and original.startswith("ask-") else q.split(" ")[0]
    question = (
        db.get("questions/" + code) if re.fullmatch("[a-f0-9]{10}", code) else None
    )
    if question and q.endswith("/search"):
        row = db.get("transactions/" + question["id"])
        if not row:
            return
        from .agents.finance import merchants, mode

        if mode(db) == "full":
            return deliver(
                db,
                e["id"],
                merchants.describe(
                    row,
                    merchants.lookup(db, row, approved=True),
                    identity.preferences(db)["language"] == "he",
                ),
            )
        suggest(db, row, approved=True)
        return deliver(
            db,
            e["id"],
            CATS.get(row.get("suggestion"), "לא זוהה בית עסק") + " · " + code,
        )
    if question:
        if not controls.legacy_write(db) or not question.get("open"):
            return deliver(db, e["id"], controls.STALE)
        c = category(q)
        if c == "unknown":
            return deliver(db, e["id"], " / ".join(CATS.values()))
        r = next(
            (r for r in active(db) if question["id"] in (r["id"], r.get("matched"))),
            None,
        )
        if not r:
            return deliver(db, e["id"], "העסקה לא נמצאה")
        r["category"] = c
        db.put("transactions/" + r["id"], r)
        if re.search("always|תמיד", q):
            db.put("rules/" + key(r["name"]), {"category": c})
        db.put("questions/" + code, dict(question, open=False))
        goals(db)
        return deliver(db, e["id"], "עודכן · " + CATS[c])
    if q in ("/budget", "תקציב") or (
        q.rstrip("?")
        in (
            "my budget",
            "my budgets",
            "show my budgets",
            "how much of my budget have i used",
            "מה התקציב שלי",
            "התקציב שלי",
        )
        and controls.mode(db) != "legacy"
    ):
        if controls.mode(db) != "legacy":
            from .agents.finance import Query, execute

            execute(db, Query(action="budgets"))
        s = summary(db, now().date().replace(day=1), now().date())
        return deliver(
            db,
            e["id"],
            "\n".join(
                CATS[g["category"]]
                + " "
                + money(s["amounts"].get(g["category"], 0))
                + " / "
                + money(g["limit"])
                for g in db.all("goals")
            )
            or "/budget fuel 1500",
        )
    if q.startswith(("/budget ", "תקציב ")):
        c = category(q)
        limit = re.search(r"\d+", q.replace(",", ""))
        if not limit or c == "unknown" or int(limit[0]) <= 0:
            return deliver(db, e["id"], "/budget fuel 1500")
        if not controls.legacy_write(db):
            return deliver(db, e["id"], controls.STALE)
        db.put("goals/" + c, dict(category=c, limit=int(limit[0]) * 100))
        return deliver(db, e["id"], "התקציב נשמר · " + CATS[c])
    from .agents import finance

    if q.startswith("/pending") or (
        q.rstrip("?")
        in (
            "what needs categorizing",
            "unclassified purchases",
            "מה נשאר לסווג",
            "מה עדיין לא סיווגתי",
        )
        and finance.mode(db) == "full"
    ):
        pending = [
            r
            for r in active(db)
            if r["category"] == "unknown" and r.get("kind", "expense") == "expense"
        ]
        from .agents.finance import merchants, mode

        if pending and mode(db) == "full":
            return merchants.batch(db, pending, e["id"], proactive=False)
        for r in pending[:5]:
            clarify(db, r)
        return deliver(db, e["id"], f"ממתינות לסיווג · {len(pending)}")
    if q.startswith("/start"):
        return deliver(
            db,
            e["id"],
            "/documents · /memory · /remember · /forget · /report · דוח חודשי\n/budget fuel 1500\n/report 2026-01-01 2026-01-31",
        )
    from . import artifacts, dialogue, runtime, spending, web

    if q.startswith(
        ("/remember", "remember ", "זכור ", "תזכור ", "/memory", "/forget")
    ):
        return deliver(db, e["id"], dialogue.converse(db, e), ephemeral=True)
    from . import imports

    if imports.handle(db, e, q):
        return
    from . import capabilities, intent

    route = intent.classify(db, q)
    if route.intent == intent.Intent.HELP or capabilities.specific(q):
        return deliver(
            db, e["id"], capabilities.help_text(db, q, route.language), ephemeral=True
        )
    from . import file_context

    if file_context.follow(db, e, q):
        return
    if e.get("callback"):
        archive.acknowledge(e["callback"])
    command = archive.command(db, q, e)
    if command:
        text = runtime.invoke(
            "document-archive", runtime.archive, archive.handle, db, e, command
        )
        if text:
            deliver(db, e["id"], text, ephemeral=True, buttons=e.get("buttons"))
        return
    if "\n" in q and artifacts.requested(q):
        return artifacts.respond(db, e)
    from .agents.finance import reads

    if reads.handle(db, e, q):
        return
    if (fields := spending.resolve(db, q)) is not None:
        return spending.respond(db, e, fields)
    if (
        artifacts.requested(q)
        and "\n" not in q
        and (
            re.search(r"\b(that|it|this|those)\b|את זה|מזה", q)
            and spending.last(db).get("kind") == "web"
            or re.search(web.CURRENT, q)
        )
    ):
        return deliver(
            db,
            e["id"],
            "Please paste the text you want in the PDF · נא להדביק את הטקסט למסמך",
            ephemeral=True,
        )
    if artifacts.requested(q):
        return artifacts.respond(db, e)
    return deliver(
        db, e["id"], dialogue.converse(db, e), ephemeral=True, buttons=e.get("buttons")
    )


@observe.measured("statement")
def statement(db, e):
    from .statements import parse, reconcile

    rows = parse(
        db.file("raw/" + e["id"]), e["ext"], e["provider"], e["period"], e["alias"]
    )
    n = reconcile(db, rows, e["provider"], e["period"], e["alias"], e.get("total"))
    return statement_result(db, e, n)


def statement_result(db, e, n):
    deliver(db, e["id"] + "-ok", f"נקלטו {n} תנועות")
    sid = key(e["provider"], e["period"], e["alias"])
    unresolved = [
        r
        for r in active(db)
        if r.get("statement") == sid
        and r["category"] == "unknown"
        and not r.get("matched")
        and r.get("kind") == "expense"
    ]
    from .agents.finance import merchants, mode

    if mode(db) == "full":
        merchants.batch(db, unresolved, e["id"] + "-review")
    else:
        for r in unresolved[:5]:
            clarify(db, r)
    goals(db)
    start = date.fromisoformat(e["period"] + "-01")
    end = (start.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    return report(db, dict(e, start=str(start), end=str(min(end, now().date()))))


def monitor(db, r):
    from statistics import median

    if (
        r["state"] in ("duplicate", "review")
        or r["currency"] != "ILS"
        or r.get("kind", "expense") != "expense"
        or r["amount"] <= 0
    ):
        return
    past = [
        x
        for x in active(db)
        if x["billing"] < r["billing"]
        and x["name"] == r["name"]
        and x["currency"] == "ILS"
        and x["amount"] > 0
        and x["state"] != "review"
    ]
    if len(past) < 3:
        return
    typical = median(x["amount"] for x in past)
    recurring = len({x["billing"][:7] for x in past}) >= 3 and all(
        abs(x["amount"] - typical) <= typical * 0.05 for x in past
    )
    if recurring and r["amount"] > 1.1 * typical:
        label = "עלייה אפשרית בתשלום חוזר"
    elif r["amount"] >= max(3 * typical, 50000):
        label = "הוצאה חריגה ביחס לעסקאות קודמות"
    else:
        return
    deliver(
        db,
        "monitor-" + r["id"],
        f"{label} · {r['merchant']} · {money(r['amount'])}",
        proactive=True,
    )


@observe.measured("purchase")
def purchase(db, e):
    r = ingest(db, e["row"])
    clarify(db, r)
    monitor(db, r)
    goals(db)
    return r


def run(db, event):
    from langgraph.graph import END, START, StateGraph

    from .file_context import direct as attachment

    routes = {
        "attachment": attachment,
        "purchase": purchase,
        "report": report,
        "statement": statement,
        "chat": chat,
    }
    graph = StateGraph(dict)
    for name, fn in routes.items():
        graph.add_node(name, lambda state, action=fn: {"result": action(db, state)})
        graph.add_edge(name, END)
    graph.add_conditional_edges(
        START, lambda state: state["type"], {k: k for k in routes}
    )
    from .agents.finance import mode
    from .runtime import AgentState, current

    token = current.set(
        AgentState()
        if event["type"] == "chat"
        or (
            event["type"] in ("statement", "purchase", "attachment")
            and mode(db) == "full"
        )
        else None
    )
    try:
        return graph.compile().invoke(event)["result"]
    finally:
        current.reset(token)

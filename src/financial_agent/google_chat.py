"""Private dispatch runs before the ordinary transcript and model paths."""

import re
import secrets
import time

import httpx

from . import archive, household, identity, observe
from . import google_intent as intent
from . import google_link as g
from .language import is_hebrew
from .store import Store, key

COMMANDS = ("/connect", "/connections", "/google", "/disconnect", "/nx g_")


def private(db: Store, q: str, reply: dict) -> bool:
    if q.lower().startswith(COMMANDS):
        return True
    if not g.allowed(db):
        return bool(db.get("google/mode", {})) if db.get(g.PATH) else False
    if (
        intent.private(q)
        or intent.private(reply.get("text", ""))
        or (
            reply.get("message_id")
            and db.get("private_replies/" + key(reply["message_id"]))
        )
    ):
        return True
    mode = db.get("google/mode", {})
    return mode.get("explicit", False) or mode.get("until", 0) > time.time()


def event(db: Store, q: str, update: int, callback: str | None) -> dict:
    ident = key("telegram", update)
    if not g.allowed(db):
        return dict(id=ident, type="google", disabled=True)
    db.update_atomic(
        "google/mode",
        lambda m: m.update(
            until=time.time() + g.TTL,
            explicit=m.get("explicit", False) or q.lower().strip() == "/google",
        ),
    )
    return dict(
        id=ident,
        type="google",
        ref=ident,
        body=g.seal(
            db,
            "message:" + ident,
            {"q": q, "callback": callback, "version": g.link(db).get("version")},
        ),
    )


def say(db: Store, text: str, buttons: list | None = None) -> None:
    for i in range(0, len(text), 3500):
        fields = dict(
            chat_id=identity.recipient(db),
            text=text[i : i + 3500],
            link_preview_options={"is_disabled": True},
        )
        if buttons and i + 3500 >= len(text):
            fields["reply_markup"] = {"inline_keyboard": buttons}
        sent = household.telegram("sendMessage", **fields)
        if sent.get("message_id"):
            db.put("private_replies/" + key(sent["message_id"]), {"private": True})


def button(text: str, cmd: str) -> dict:
    return household.button(text, "g_" + cmd)


def welcome(db: Store) -> None:
    """Best effort. A failed invitation must never replay the preceding chat."""
    try:
        if (
            not g.allowed(db)
            or db.get("google/offer")
            or g.link(db)
            or db.get("google/flow")
        ):
            return

        def claim(row):
            if not row:
                row["shown"] = True
                return True
            return False

        if db.update_atomic("google/offer", claim):
            offer(db, intro=True)
    except Exception:
        observe.emit("google.connect", "failed", code="INTERNAL_ERROR")


def hebrew(db: Store, q: str = "") -> bool:
    if is_hebrew(q):
        return True
    if q and not q.startswith("/") and re.search("[a-z]", q, re.I):
        return False
    return identity.preferences(db)["language"] == "he"


def offer(
    db: Store,
    service: str = "",
    task: str = "",
    *,
    he: bool | None = None,
    intro: bool = False,
    reconnect: bool = False,
    restart: bool = False,
) -> None:
    if he is None:
        he = hebrew(db, task)
    flow = db.get("google/flow", {})
    resume = {}
    if flow.get("expires", 0) > time.time() and flow.get("epoch") == g.generation(db):
        if flow.get("nonce") and not restart:
            return say(
                db,
                "החיבור כבר התחיל בדפדפן. להתחלה מחדש: /connect"
                if he
                else "Finish connecting in your browser, or restart with /connect.",
            )
        saved = flow.get("resume", {})
        if (
            saved.get("expires", 0) > time.time()
            and saved.get("session") == identity.session(db)
            and not task
        ):
            missing = set(flow["services"]) - set(g.link(db).get("services", []))
            if len(missing) == 1 and (not service or service in missing):
                service = missing.pop()
                resume = saved
    pair = db.get("google/pair", {})
    if pair.get("expires", 0) > time.time():
        return say(
            db,
            "כדי לסיים את החיבור, חזרו לדפדפן."
            if he
            else "Finish connecting in the browser you used to sign in.",
        )
    if pair:
        db.delete("google/pair")
    if db.keys("revocations"):
        return say(
            db,
            "הניתוק בתהליך. נסו שוב בהמשך."
            if he
            else "Still disconnecting. Try again shortly.",
        )
    try:
        bot = household.telegram("getMe").get("username", "")
    except httpx.HTTPError:
        bot = ""
    urls = g.choices(
        db,
        [service] if service else list(intent.SERVICES),
        bot=bot,
        task=task,
        he=he,
        resume=resume,
    )
    db.put("google/offer", {"shown": True})
    labels = {"gmail": "✉️ Gmail", "calendar": "📅 Google Calendar"}
    rows = [
        [
            dict(
                text=labels[k]
                if not service
                else (("חיבור ל־" if he else "Connect ") + intent.SERVICES[k].label),
                url=url,
            )
        ]
        for k, url in urls.items()
    ]
    if reconnect:
        label = intent.SERVICES[service].label
        rows[0][0]["text"] = "🔗 התחברות מחדש" if he else "🔗 Reconnect Google"
        text = (
            f"החיבור שלך ל-Google פג תוקף. אפשר להתחבר מחדש כדי להשתמש ב-{label}."
            if he
            else f"Your Google connection has expired. Reconnect to use {label}."
        )
    elif service == "calendar":
        text = (
            "אפשר לחבר את היומן כאן כדי שאוכל לבדוק את הלו״ז. אבקש אישור לפני כל שינוי."
            if he
            else "Connect Google Calendar so I can check your schedule. I’ll ask before changing any events."
        )
    elif service == "gmail":
        text = (
            "אפשר לחבר כאן את Gmail כדי שאוכל לבדוק את הדואר. אבקש אישור לפני שמירה או שליחה."
            if he
            else "Connect Gmail so I can read mail and draft replies. I’ll ask before saving or sending anything."
        )
    else:
        text = (
            "מה תרצו לחבר?\n\n✉️ Gmail — קריאת מיילים וניסוח תשובות\n📅 יומן Google — בדיקת הלו״ז ותיאום פגישות\n\nאבקש אישור לפני כל שינוי."
            if he
            else "Which app would you like to connect?\n\n✉️ Gmail — read mail and draft replies\n📅 Google Calendar — check your day and schedule meetings\n\nI’ll ask before making changes."
        )
    text += (
        "\n\nפתחו בדפדפן תוך 10 דקות."
        if he
        else "\n\nOpen in your browser within 10 minutes."
    )
    if intro:
        text += "\nלקישור חדש ‎/connect" if he else "\nRefresh with /connect"
    if db.get("google/mode", {}).get("explicit"):
        text += "\nמצב פרטי · /google exit" if he else "\nPrivate chat · /google exit"
    if intro:
        ticket = key(next(iter(urls.values())).split("ticket=")[1])[:16]
        rows.append(
            [
                button("פרטיות" if he else "Privacy", "privacy " + ticket),
                button("אחר כך" if he else "Maybe later", "later " + ticket),
            ]
        )
    say(db, text, rows)


def resume(db: Store, version: str) -> None:
    from . import workspace

    session = identity.session(db)

    def take(row):
        if (
            row.get("version") == version
            and row.get("session") == session
            and row.get("expires", 0) > time.time()
        ):
            body = row["body"]
            row.clear()
            return body

    if g.link(db).get("version") == version and (
        body := db.update_atomic(g.RESUME, take)
    ):
        task = g.unseal(db, "resume", body)["q"]
        return workspace.respond(db, task)
    say(db, "Request expired. Ask again. · הבקשה פגה, שאלו שוב.")


def review(db: Store, pin: str) -> None:
    def claim(row):
        if (
            row.get("pin") == key(pin)
            and row["expires"] > time.time()
            and row["epoch"] == g.generation(db)
        ):
            row.pop("pin")
            row["review"] = True
            return row

    pair = db.update_atomic("google/pair", claim)
    if not pair:
        return say(db, "Expired or invalid code · קוד שגוי או פג תוקף")
    he = pair.get("he", False)
    email = g.unseal(db, "grant", pair["grant"])["email"]
    say(
        db,
        ("לחבר את החשבון הזה?\n" if he else "Connect this account?\n")
        + email
        + "\n"
        + ", ".join(pair["services"]),
        [[button("אישור" if he else "Confirm", "link " + pair["version"])]],
    )


def menu(db: Store, he: bool | None = None) -> None:
    row = g.link(db)
    if he is None:
        he = hebrew(db)
    if not row:
        flow = db.get("google/flow", {})
        if (
            flow.get("ticket")
            and flow.get("resume", {}).get("session") == identity.session(db)
            and flow["expires"] > time.time()
        ):
            return say(
                db,
                "החיבור ממתין. הקישור בהודעה הקודמת עדיין פעיל. לחידוש /connect"
                if he
                else "Sign-in pending. Use the previous link or refresh with /connect.",
            )
        return offer(db, he=he)
    email = g.unseal(db, "grant", row["grant"])["email"]
    services = ", ".join(intent.SERVICES[name].label for name in row["services"])
    text = ("מחובר" if he else "Connected") + " · " + services + "\n" + email
    if db.get("google/mode", {}).get("explicit"):
        text += "\n/google exit"
    rows = []
    for name, spec in intent.SERVICES.items():
        if name in row["services"]:
            label = "חיבור מחדש" if he else "Reconnect"
        else:
            label = "חיבור" if he else "Connect"
        rows.append([button(label + " · " + spec.label, name)])
    ai = (
        ("כיבוי AI" if he else "Disable AI")
        if row.get("ai")
        else ("פרטיות AI" if he else "Review AI options")
    )
    rows.append(
        [
            button(ai, "off" if row.get("ai") else "info"),
            button("ניתוק" if he else "Disconnect", "disconnect"),
        ]
    )
    say(db, text, rows)


def ai_choice(db: Store, he: bool) -> tuple[str, list]:
    nonce = secrets.token_hex(10)
    db.put(
        "google/check",
        dict(
            action="choice",
            version=g.link(db)["version"],
            nonce=nonce,
            expires=time.time() + 300,
        ),
    )
    text = (
        "לאפשר ל־Vertex AI להבין בקשות חופשיות ולסכם מידע? רק הבקשה והמידע הנחוץ מ־Gmail או מהיומן יישלחו. אפשר להמשיך בלי AI ולשנות ב־/connections. כל שינוי דורש אישור."
        if he
        else "Use Vertex AI for Gmail and Calendar requests and summaries? It receives your request and only the Gmail or Calendar details needed. Basic reads work without AI. Change this in /connections. Every write still needs approval."
    )
    return text, [
        button("לאפשר AI" if he else "Allow AI", "allow " + nonce),
        button("בלי AI" if he else "Keep AI off", "decline " + nonce),
    ]


def choose_ai(db: Store, cmd: str) -> None:
    action, _, nonce = cmd.partition(" ")

    def take(check):
        if (
            check.get("action") == "choice"
            and check.get("nonce") == nonce
            and check["expires"] > time.time()
        ):
            version = check["version"]
            check.clear()
            return version

    version = db.update_atomic("google/check", take)

    def apply(row):
        if version and row.get("version") == version:
            row["ai"] = action == "allow"
            return True

    if not version or not db.update_atomic(g.PATH, apply):
        return say(db, "Choice expired. Use /connections · הבחירה פגה")
    db.delete(g.PRIVATE)
    say(
        db,
        "Google AI enabled · הופעל" if action == "allow" else "Google AI off · כבוי",
        resume_rows(db, version, hebrew(db, "")),
    )


def resume_rows(db: Store, version: str, he: bool) -> list:
    task = db.get(g.RESUME, {})
    if (
        task.get("version") == version
        and task.get("expires", 0) > time.time()
        and task.get("session") == identity.session(db)
    ):
        return [[button("המשך" if he else "Continue", "resume " + version)]]
    return []


def handle(db: Store, e: dict) -> None:
    if not g.allowed(db) or e.get("disabled"):
        return say(db, "Google is unavailable · השירות אינו זמין")
    if time.time() - e["created"] > g.TTL:
        return say(db, "Request expired · הבקשה פגה")
    try:
        data = g.unseal(db, "message:" + e["ref"], e["body"])
        if data.get("version") != g.link(db).get("version"):
            return say(db, "Connection changed. Ask again. · החיבור השתנה")
        if data.get("callback"):
            archive.acknowledge(data["callback"])
        from . import runtime

        state = runtime.current.set(runtime.AgentState())
        try:
            if data["q"].startswith("/nx g_") and not data.get("callback"):
                return say(db, "Use the button · לחצו על הכפתור")
            command(db, data["q"].strip(), bool(data.get("callback")))
        finally:
            runtime.current.reset(state)
    except g.GrantExpired as exc:
        offer(db, exc.service, he=hebrew(db, data["q"]), reconnect=True)
    except Exception:
        observe.emit("google.connect", "failed", code="INTERNAL_ERROR")
        say(
            db,
            "Could not verify completion. Check Google before retrying. /connections · בדקו בגוגל לפני ניסיון נוסף",
        )


def command(db: Store, q: str, callback: bool = False) -> None:
    cmd = q.lower().removeprefix("/nx g_")
    if cmd in ("/google exit", "/google off"):
        db.commit({g.RESUME: {}, g.PRIVATE: {}, "google/mode": {}})
        return say(db, "Regular chat resumed · חזרה לשיחה רגילה")
    db.update_atomic(
        "google/mode",
        lambda m: m.update(
            until=time.time() + g.TTL,
            explicit=m.get("explicit", False) or q.lower().strip() == "/google",
        ),
    )
    if callback and (cmd == "later" or cmd.startswith("later ")):
        db.put("google/offer", {"dismissed": True})
        if cmd.startswith("later "):

            def dismiss(flow):
                if any(
                    k[:16] == cmd[6:]
                    for k in [flow.get("ticket", ""), *flow.get("options", {})]
                ):
                    flow.clear()
                    return True
                return False

            if not db.update_atomic("google/flow", dismiss):
                return say(db, "Expired · פג תוקף")
        if not db.get("google/mode", {}).get("explicit"):
            db.delete("google/mode")
        return say(
            db, "Available in Settings → Google Workspace. · אפשר לחבר דרך ההגדרות."
        )
    if callback and (cmd == "privacy" or cmd.startswith("privacy ")):
        return say(
            db,
            "Google requests stay out of dashboard history. Telegram keeps copies. Vertex AI is optional. Each change needs confirmation.\nבקשות גוגל לא נשמרות בהיסטוריית לוח הבקרה. טלגרם שומר עותקים. בינה מלאכותית היא לבחירה וכל שינוי דורש אישור.",
            [
                [
                    button("Google Workspace", "menu"),
                    button("Maybe later · אחר כך", "later" + cmd[7:]),
                ]
            ],
        )
    if q.startswith(("/nx g_allow ", "/nx g_decline ")):
        if callback:
            return choose_ai(db, cmd)
        return say(db, "Use the buttons · השתמשו בכפתורים")
    if callback and cmd == "today":
        from . import workspace

        return workspace.respond(db, "calendar today")
    if callback and cmd.startswith("resume "):
        return resume(db, cmd[7:])
    if cmd == "/connect" and not g.link(db):
        return offer(db, restart=True)
    if cmd in ("/google", "/connect", "/connections") or (callback and cmd == "menu"):
        return menu(db)
    if cmd in ("/connect gmail", "/connect calendar") or (
        callback and cmd in intent.SERVICES
    ):
        return offer(db, cmd.split()[-1], restart=True)
    if cmd.startswith("/google pair "):
        return review(db, cmd.split()[-1])
    if not callback and re.fullmatch(
        r"(?:שלח לי (?:כיצד לחבר|קישור|לינק)|איך לחבר|send (?:me )?(?:the )?link|how do i connect)[.?!]?",
        cmd,
    ):
        return offer(db, he=hebrew(db, q))
    if callback and cmd.startswith("link "):
        he = db.get("google/pair", {}).get("he", False)
        if g.confirm(db, cmd[5:]):
            from . import briefings

            options = resume_rows(db, cmd[5:], he)
            text = "החיבור הושלם." if he else "Connected."
            if options:
                text += (
                    " להמשיך בבקשה הקודמת?" if he else " Continue your earlier request?"
                )
            if "ai" not in g.link(db):
                prompt, buttons = ai_choice(db, he)
                text += "\n\n" + prompt
                options.append(buttons)
            return say(db, text, options + briefings.controls(db))
        return say(db, "Unable to connect · לא ניתן להתחבר")
    if (
        not callback
        and (intent.services(q) or intent.GOOGLE.search(q))
        and intent.REMOVE.search(q)
    ):
        cmd = "/disconnect"
    if callback and cmd == "info":
        if not g.link(db):
            return menu(db)
        text, buttons = ai_choice(db, hebrew(db, q))
        return say(db, text, [buttons])
    if cmd == "/disconnect" or (callback and cmd == "disconnect"):
        nonce = secrets.token_hex(10)
        db.put(
            "google/check",
            dict(
                action="unlink",
                nonce=nonce,
                version=g.link(db).get("version"),
                expires=time.time() + 300,
            ),
        )
        return say(
            db,
            "Disconnect all Google services? · לנתק את כל שירותי גוגל?",
            [[button("Confirm · אישור", "unlink " + nonce)]],
        )
    if callback and cmd.startswith("unlink "):
        check = db.get("google/check", {})
        if (
            check.get("expires", 0) <= time.time()
            or check.get("action") != "unlink"
            or check.get("version") != g.link(db).get("version")
            or cmd != "unlink " + check["nonce"]
        ):
            return menu(db)
        db.delete("google/check")
        g.disconnect(db)
        return say(db, "Disconnected · נותק")
    if callback and cmd == "off":
        db.delete("google/check")
        if g.link(db):
            db.update_atomic(g.PATH, lambda row: row.update(ai=False))
            db.delete(g.PRIVATE)
        return menu(db)
    if callback and cmd.startswith("ai "):
        return menu(db)
    from . import workspace

    if not callback and not cmd.startswith(("{", "/google {")):
        selected = intent.services(q)
        if (
            not selected
            and intent.GOOGLE.search(q)
            and not g.link(db)
            and not intent.OTHER.search(q)
        ):
            return menu(db, he=hebrew(db, q))
        if intent.ACCOUNTS.search(q):
            return menu(db)
        if intent.PUBLIC.fullmatch(q):
            return say(
                db,
                "Gmail sends and organizes email. Google Calendar manages appointments and reminders.\nGmail משמש לשליחה וארגון דואר ויומן גוגל לניהול אירועים ותזכורות.",
            )
        if intent.OTHER.search(q):
            return say(
                db,
                "Only Gmail and Google Calendar are supported. · כרגע זמינים רק Gmail ויומן גוגל.",
            )
        if cmd.startswith("find mail "):
            if "gmail" not in g.link(db).get("services", []):
                return offer(db, "gmail", q)
            return workspace.respond(db, q)
        if intent.LINK.search(q) and (selected or intent.GOOGLE.search(q)):
            if len(selected) == 1 and selected[0] not in g.link(db).get("services", []):
                return offer(db, selected[0], he=hebrew(db, q))
            return menu(db)
        if intent.STATUS.search(q) and (intent.GOOGLE.search(q) or selected):
            return menu(db)
        if len(selected) == 1 and selected[0] not in g.link(db).get("services", []):
            return offer(db, selected[0], q)
    return workspace.respond(db, q, callback)

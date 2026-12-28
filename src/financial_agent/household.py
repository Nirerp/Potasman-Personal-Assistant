"""Telegram account controls. Never route invitation tokens or consent through models."""

import os
import re
import time

import httpx

from . import archive, membership
from . import identity as ids
from .store import Store, key

COMMANDS = {
    "/remove",
    "/delete_account",
    "/suspend",
    "/reactivate",
    "/start",
    "/invite",
    "/members",
    "/revoke_invite",
    "/privacy",
    "/nx",
}
COMMANDS.update({"/settings", "/profile", "/providers", "/new", "/name", "/reports"})
SHORTCUTS = {
    "/nx documents": "/documents",
    "/nx report": "/report",
    "/nx previous": "/report last month",
    "/expenses": "Show my spending this month",
    "/nx expenses": "Show my spending this month",
}
PRIVACY = {
    "en": "Potasman processes your messages, files and financial records. Telegram keeps its copies. Filtered questions, preferences and summaries may reach AI providers. Public searches go to Google. The bot owner can read your recorded messages, replies and tool details, including financial text, for up to 90 days. Sharing is required. /memory off only stops personalization. /privacy withdraw suspends access and erases recorded history. Saved finances, PDFs and preferences remain until confirmed account deletion with /delete_account. Never send passwords.",
    "he": "Potasman מעבד הודעות, קבצים ונתונים כספיים. עותקים נשמרים בטלגרם. שאלות מסוננות, העדפות וסיכומים עשויים להישלח לספקי בינה מלאכותית. חיפוש ציבורי מועבר לגוגל. בעל הבוט יכול לקרוא הודעות, תשובות ופרטי כלים מוקלטים, כולל תוכן כספי, עד 90 יום. השיתוף נדרש לשימוש. ‎/memory off מפסיק התאמה אישית בלבד. ‎/privacy withdraw משעה גישה ומוחק היסטוריה מוקלטת. נתונים כספיים, מסמכים והעדפות נשמרים עד מחיקת חשבון באישור דרך ‎/delete_account. אין לשלוח סיסמאות.",
}


def button(label: str, action: str) -> dict:
    return {"text": label, "callback_data": "/nx " + action}


def telegram(method: str, **body) -> dict:
    res = httpx.post(
        "https://api.telegram.org/bot" + os.environ["TELEGRAM_TOKEN"] + "/" + method,
        json=body,
        timeout=10,
    )
    res.raise_for_status()
    return res.json()["result"]


def send(db: Store, text: str, buttons: list | None = None) -> None:
    if not ids.current(db, pending=True):
        return
    target = db.context.chat if db.context else ids.recipient(db)
    fields = dict(chat_id=target, text=text, link_preview_options={"is_disabled": True})
    if buttons:
        fields["reply_markup"] = {"inline_keyboard": buttons}
    telegram("sendMessage", **fields)


def route(
    root: Store, chat: str, message: dict, question: str, update: int
) -> tuple[Store, dict | None] | None:
    """Resolve before persistence. An invite can only produce a neutral welcome event."""
    user = ids.resolve(root, chat, pending=True)
    if message["from"].get("is_bot"):
        return None
    if question.startswith("/start "):
        if (
            not user
            or (
                not user.admin
                and ids.preferences(root.scoped(user))["status"] == "removed"
            )
        ) and not ids.claim(
            root, chat, question[7:].strip(), str(message["from"].get("first_name", ""))
        ):
            return None
        user = ids.resolve(root, chat, pending=True)
        question = "/start"
    if user is None:
        return None
    db = root if user.admin else root.scoped(user)
    if question.split(" ", 1)[0] in COMMANDS and not message.get("document"):
        return db, dict(
            type="control", id=key("telegram", update), command=question[:100]
        )
    return (db, None) if ids.current(db) else None


def pending(db: Store, u: dict, action: str) -> None:
    root = db.registry_root
    uid = db.owner
    he = u["language"] == "he"
    if u["status"] == "language":
        if action not in ("en", "he"):
            return send(
                db,
                "Welcome to Potasman · ברוכים הבאים\nChoose language · בחירת שפה",
                [[button("עברית", "he"), button("English", "en")]],
            )

        def choose(data):
            row = data["members"][uid]
            if row["status"] == "language":
                row.update(language=action, status="pending")

        ids.edit(root, choose)
        he = action == "he"
        send(
            root,
            "Membership request · "
            + u["name"]
            + f" · {uid[:6]}\nCompare this code privately with the claimant before approval.",
            approval(uid, u["epoch"]),
        )
        return send(
            db,
            (
                "ממתינים לאישור מנהל · קוד לאימות"
                if he
                else "Waiting for owner approval · Verification code"
            )
            + " · "
            + uid[:6],
        )
    if u["status"] == "pending":
        return send(
            db,
            (
                "ממתינים לאישור מנהל · קוד לאימות"
                if he
                else "Waiting for owner approval · Verification code"
            )
            + " · "
            + uid[:6],
        )
    if u["status"] == "consent":
        if action == f"accept {u['epoch']}":

            def accept(data):
                row = data["members"][uid]
                if row["status"] == "consent" and row["epoch"] == u["epoch"]:
                    row.update(
                        status="active", consent=ids.CONSENT, accepted=time.time()
                    )

            ids.edit(root, accept)
            return home(db)
        if action == f"decline {u['epoch']}":
            ids.edit(root, lambda d: d["members"][uid].update(status="suspended"))
            return send(db, "החשבון אינו פעיל" if he else "Account inactive.")
        return send(
            db,
            PRIVACY[u["language"]],
            [
                [
                    button("אני מסכים/ה" if he else "I agree", f"accept {u['epoch']}"),
                    button("דחייה" if he else "Decline", f"decline {u['epoch']}"),
                ]
            ],
        )
    return send(db, "הגישה מושעית" if he else "Access suspended.")


def approval(uid: str, epoch: int) -> list:
    uid += f" {epoch}"
    return [[button("Approve", "approve " + uid), button("Reject", "reject " + uid)]]


def actions(uid: str, u: dict) -> list | None:
    if u.get("purge"):
        return None
    if u["status"] == "pending":
        return approval(uid, u["epoch"])
    if u["status"] in ("active", "consent", "suspended"):
        verb = "reactivate" if u["status"] == "suspended" else "suspend"
        return [[button(verb.title(), f"{verb} {uid} {u['epoch']}")]]
    return None


def administer(root: Store, action: str) -> bool:
    verb, _, uid = action.partition(" ")
    if verb == "invite":
        username = telegram("getMe")["username"]
        token = ids.invite(root)
        send(
            root,
            f"Single use · 24 hours\nhttps://t.me/{username}?start={token}"
            if token
            else "Revoke an outstanding invitation first.",
        )
    elif verb == "revoke_invite":
        ids.edit(root, lambda d: d.update(invites={}))
        send(root, "All unclaimed invitations revoked.")
    elif verb == "remove" and not uid:
        rows = [
            [button(u["name"] + " · " + i[:6], f"remove {i} {u['epoch']}")]
            for i, u in ids.registry(root).get("members", {}).items()
            if not u.get("purge") and u["status"] in ("active", "suspended", "consent")
        ]
        send(
            root,
            "Select a member to remove." if rows else "No removable members.",
            rows,
        )
    elif verb == "remove":
        uid, _, version = uid.partition(" ")
        token = membership.removal(
            root, uid, int(version) if version.isdecimal() else -1
        )
        if token:
            name = ids.registry(root)["members"][uid]["name"]
            send(
                root,
                f"Remove {name} · {uid[:6]}? Access and Google connections will stop. Shared history will be erased. Ledger, PDFs and preferences remain. A new invitation is required. Confirm within five minutes.",
                [
                    [
                        button("Confirm removal", "drop " + token),
                        button("Cancel", "keep " + token),
                    ]
                ],
            )
        else:
            send(root, "Refresh /remove.")
    elif verb in ("drop", "keep"):
        for ident, u in ids.registry(root).get("members", {}).items():
            if u.get("removal") == key(uid):
                if verb == "keep":
                    ids.edit(root, lambda d: d["members"][ident].pop("removal", None))
                    send(root, "Cancelled.")
                    return True
                if membership.transition(root, ident, "remove " + uid, u["epoch"]):
                    membership.cleanup(root, ident)
                    send(root, "Member removed.")
                    return True
        send(root, "Expired or already handled.")
    elif verb == "members":
        users = ids.registry(root).get("members", {})
        send(
            root,
            f"Members · {len(users)}",
            [
                [
                    button("Invite", "invite"),
                    button("Revoke all invites", "revoke_invite"),
                ]
            ],
        )
        for ident, u in users.items():
            send(
                root,
                u["name"] + " · " + ident[:6] + " · " + u["status"],
                actions(ident, u),
            )
    elif verb in ("suspend", "reactivate"):
        uid, _, version = uid.partition(" ")
        db = membership.transition(
            root, uid, verb, int(version) if version.isdecimal() else -1
        )
        if db and verb == "reactivate":
            pending(db, ids.preferences(db), "")
        if db and verb == "suspend":
            membership.cleanup(root, uid)
        send(
            root,
            "Membership updated." if db else "Refresh /members to see current access.",
        )
    elif verb in ("approve", "reject"):
        uid, _, version = uid.partition(" ")

        def decide(data):
            u = data.get("members", {}).get(uid)
            if not u or u["status"] != "pending" or str(u["epoch"]) != (version or "1"):
                return
            if verb == "reject":
                if u.get("returning"):
                    u.update(status="removed", epoch=u["epoch"] + 1)
                    return
                del data["bindings"][u["chat"]]
                del data["members"][uid]
                return
            u["status"] = "consent"
            return u

        u = ids.edit(root, decide)
        if u:
            pending(ids.member(root, uid, pending=True), u, "")
        send(root, "Request processed.")
    else:
        return False
    return True


def handle(db: Store, event: dict) -> None:
    if event.get("callback"):
        archive.acknowledge(event["callback"])
    action = event["command"].removeprefix("/nx ").removeprefix("/")
    if db.context is None and administer(db, action):
        return
    if db.context:
        u = ids.registry(db.registry_root)["members"][db.owner]
        he = u["language"] == "he"
        if action == "delete_account":
            token = membership.challenge(db)
            return send(
                db,
                "מחיקת החשבון כולל דוחות והוצאות לצמיתות? האישור תקף לחמש דקות."
                if he
                else "Permanently erase this account, ledger and PDFs? Confirmation expires in five minutes.",
                [
                    [
                        button(
                            "מחיקה לצמיתות" if he else "Delete permanently",
                            "delete " + token,
                        )
                    ]
                ],
            )
        if action == "privacy withdraw" or action.startswith("delete "):
            deleting = action.startswith("delete ")
            changed = membership.transition(
                db.registry_root,
                db.owner,
                action if deleting else "suspend",
                u["epoch"],
            )
            if not changed:
                return send(db, "אין שינוי" if he else "No change.")
            if deleting:
                return send(
                    changed,
                    "החשבון יימחק בסבב הניקוי הבא"
                    if he
                    else "Account locked. Deletion queued for the next cleanup.",
                )
            membership.cleanup(db.registry_root, db.owner)
            return send(
                changed,
                "השיתוף הופסק והגישה הושעתה"
                if he
                else "Sharing stopped. Access suspended.",
            )
        if not ids.active(u):
            return pending(db, u, action)
        if action == "privacy":
            return send(
                db,
                PRIVACY[u["language"]],
                [
                    [
                        button(
                            "הפסקת שיתוף והשעיה" if he else "Withdraw & suspend",
                            "privacy withdraw",
                        )
                    ]
                ],
            )
    personal(db, action, event)


MENU = {
    "new": ("New chat", "שיחה חדשה"),
    "expenses": ("My expenses", "ההוצאות שלי"),
    "reports": ("Reports", "דוחות"),
    "documents": ("Documents", "מסמכים"),
    "memory": ("My memory", "הזיכרון שלי"),
    "settings": ("Settings", "הגדרות"),
    "privacy": ("Privacy", "פרטיות"),
    "help": ("Help", "עזרה"),
}


def menu(db: Store, he: bool) -> None:
    commands = dict(MENU, reminders=("Reminders", "תזכורות"))
    if not db.context:
        commands.update(
            remove=("Remove member", "הסרת משתמש"),
            members=("Manage members", "ניהול משתמשים"),
            invite=("Invite member", "הזמנה"),
        )
    try:
        telegram(
            "setMyCommands",
            scope=dict(type="chat", chat_id=ids.recipient(db)),
            commands=[
                dict(command=k, description=v[int(he)]) for k, v in commands.items()
            ],
        )
    except httpx.HTTPError:
        from . import observe

        observe.emit("telegram.message", "failed", code="TELEGRAM_DELIVERY_FAILED")


def google_rows(db: Store) -> list:
    from . import briefings
    from .google_link import allowed

    return (
        [[button("Google Workspace", "g_menu")], *briefings.controls(db)]
        if allowed(db)
        else []
    )


def home(db: Store) -> None:
    prefs = ids.preferences(db)
    he = prefs["language"] == "he"
    menu(db, he)
    keys = ["expenses", "reports", "documents", "new", "settings", "help"]
    rows = [
        [button(MENU[k][he], k) for k in keys[i : i + 2]]
        for i in range(0, len(keys), 2)
    ]
    if not db.context:
        rows.append([button("Members", "members")])
    rows.append([button("תזכורות" if he else "Reminders", "r_list")])
    rows.extend(google_rows(db))
    welcome = "שלום" if he else "Welcome"
    hint = (
        "אפשר לשאול שאלה, לשלוח קובץ או לבחור פעולה. התאמה אישית בהגדרות."
        if he
        else "Ask a question, send a file or choose an action. Personalize under Settings."
    )
    send(db, f"{welcome}, {prefs['name']}!\n{hint}", rows)
    from . import google_chat

    google_chat.welcome(db)


def settings(db: Store, action: str, event_id: str) -> None:
    prefs = ids.preferences(db)
    name = action.removeprefix("name ").strip()
    changes = {}
    if action in ("english", "hebrew"):
        changes["language"] = "he" if action == "hebrew" else "en"
    elif action.startswith("name ") and re.fullmatch(r"[a-zA-Zא-ת '’-]{1,40}", name):
        changes["name"] = name
    elif action in ("isracard", "leumi"):
        changes["providers"] = sorted(set(prefs["providers"]) ^ {action})
    elif action in ("monthly", "notify"):
        changes[action] = not prefs[action]
    if changes and prefs.get("setting_event") != event_id:
        changes["setting_event"] = event_id
        if db.context:
            ids.edit(db.registry_root, lambda d: d["members"][db.owner].update(changes))
        else:
            db.put("context/profile", dict(prefs, **changes))
        prefs.update(changes)
    he = prefs["language"] == "he"
    if "language" in changes:
        menu(db, he)

    def flag(value):
        return "✓ " if value else "○ "

    memory = db.get("context/settings", {}).get("enabled", True)
    hint = (
        "לשינוי השם שלחו ‎/name ושם פרטי"
        if he
        else "To change your name send /name followed by your first name."
    )
    send(
        db,
        f"{prefs['name']} · ILS · Asia/Jerusalem\n{hint}",
        [
            [button("עברית", "hebrew"), button("English", "english")],
            [
                button(flag(k in prefs["providers"]) + label, k)
                for k, label in [("isracard", "Isracard"), ("leumi", "Leumi")]
            ],
            [
                button(
                    flag(prefs["monthly"]) + ("דוח חודשי" if he else "Monthly PDF"),
                    "monthly",
                ),
                button(
                    flag(prefs["notify"]) + ("התראות" if he else "Notifications"),
                    "notify",
                ),
            ],
            [
                button(
                    flag(memory) + MENU["memory"][he],
                    "memory off" if memory else "memory on",
                ),
                button(MENU["privacy"][he], "privacy"),
            ],
            *google_rows(db),
            [button("סיום" if he else "Done", "start")],
        ],
    )


def personal(db: Store, action: str, event: dict) -> None:
    from . import capabilities, dialogue

    prefs = ids.preferences(db)
    he = prefs["language"] == "he"
    if action == "new":
        ids.reset(db, event["id"])
        if db.context:
            db = ids.member(db.registry_root, db.owner)
        return send(
            db,
            "שיחה חדשה. ההעדפות והמסמכים נשמרו."
            if he
            else "New chat. Saved preferences and documents are unchanged.",
        )
    if action in (
        "settings",
        "profile",
        "providers",
        "hebrew",
        "english",
        "leumi",
        "isracard",
        "monthly",
        "notify",
    ) or action.startswith("name "):
        return settings(db, action, event["id"])
    if action in ("memory off", "memory on"):
        dialogue.control(db, "/" + action)
        return settings(db, "settings", event["id"])
    if action == "help":
        return send(db, capabilities.help_text(db, "/help", prefs["language"]))
    if action == "privacy":
        return send(
            db, "Owner history controls · Potasman → Settings → Privacy & history"
        )
    if action == "reports":
        return send(
            db,
            "דוחות" if he else "Reports",
            [
                [
                    button("החודש" if he else "This month", "report"),
                    button("חודש קודם" if he else "Last month", "previous"),
                ],
                [button(MENU["documents"][he], "documents")],
            ],
        )
    return home(db)

"""Short-lived user-supplied public filters. Never persist model answers."""

import re
import secrets
import time

from ... import identity, spending, web
from ...store import Store, key
from . import Query, mode

WEATHER = r"\b(weather|rain)\b|מזג (?:ה)?אוויר|גשם"
ACTIVITY = r"\b(parks?|shows?|concerts?|events?|tickets|performances|opening hours)\b|פארקים|הצגות|הצגה|אירועים|הופעות|מופיע|שעות פתיחה|פעילויות"
LOCAL = f"(?i){WEATHER}|{ACTIVITY}|\\bforecast\\b|תחזית"
COMPARE = r"(?i)\b(compare|versus|vs|comparison|difference between)\b|השוו?ה|השוואת|מה ההבדל בין"
EXPLANATION = r"(?i)\b(?:what is|what['’]s|explain|describe) (?:the )?difference between\b|מה ההבדל בין|^compare .+ and |^השוו?ה בין "
EVIDENCE = (
    r"(?i)\d|\b(search|google|online|internet|web|urls?|now|citations?|cite|links?|references?|sources?|verify|prices?|costs?|buy|best|models?|plans?|"
    r"specs?|versions?|products?|rates?|vs|versus|available|recent|new)\b"
    r"|חפש|גוגל|אינטרנט|ברשת|הפניות|הפניה|עכשיו|קישור|לינק|אסמכת|מקור|מחיר|עלות|קנייה|לקנות|כדאי|דגמ|דגם|מפרט|גרס|מוצר|זמין|חדש|מול|לעומת"
)
WHEN = r"(?i)\b(this weekend|next week|this week|today|tomorrow|tonight|saturday|friday)\b|בסוף השבוע|השבוע|היום|מחר|בשבת|בשישי"
FOLLOW = r"(?i)^(?:what about |how about |and |only |just |ומה לגבי |מה לגבי |ומחר|ובשבוע|רק |ומה עם |וב)"
CITIES = r"(?i)\b(?:Kfar Saba|Haifa|Tel Aviv|Jerusalem|Raanana|Ra'anana|London|Paris|New York|Berlin|Tokyo)\b|כפר סבא|חיפה|תל אביב|ירושלים|רעננה|לונדון|פריז|ניו יורק|ברלין|טוקיו"
CITY = r"[A-Za-zא-ת][A-Za-zא-ת'’-]*(?: [A-Za-zא-ת][A-Za-zא-ת'’-]*){0,3}"


def forecast_only(prompt: str) -> bool:
    return bool(
        re.search(WEATHER, prompt, re.I)
        and not re.search(ACTIVITY, prompt, re.I)
        # Preserve the full instructions when another task may be joined.
        and not re.search(r"(?i)\b(and|also|plus)\b|\bו[א-ת]{2,}|[;&+]", prompt)
    )


def enabled(db):
    return db.get("context/settings", {}).get("enabled", True)


def get(db):
    if enabled(db):
        record = db.get("context/research", {})
        if record.get("expires", 0) > time.time() and record.get(
            "session"
        ) == identity.session(db):
            return record
    return {}


def remember(db, query, **fields):
    if enabled(db):
        db.put(
            "context/research",
            dict(
                query=query.model_dump(),
                session=identity.session(db),
                expires=time.time() + 86400,
                **fields,
            ),
        )


# Bare "in" and Hebrew ב also introduce time, language and formatting.
# Only accept unknown names after an explicit geographic marker.
PLACE = r"(?:\bnear |\bin the city of |\bבאזור |\bבעיר )"


def place_text(text: str) -> str:
    # Keep offsets so an unconfirmed destination can be removed without
    # discarding the user's time and formatting constraints.
    modifiers = (
        r"(?i)\bin (?:one sentence|the morning|the afternoon|the evening|English|Hebrew|brief)\b"
        r"|\bב(?:בוקר|צהריים|ערב|לילה|משפט אחד|קצרה|אנגלית|עברית)\b"
    )
    return re.sub(modifiers, lambda match: " " * len(match[0]), text).rstrip("?.! ")


def location(text: str) -> str:
    if found := re.search(CITIES, text):
        return found[0]
    found = re.search(PLACE + "(" + CITY + r")[?.! ]*$", place_text(text), re.I)
    return found[1] if found else ""


def ambiguous_place(text: str) -> re.Match[str] | None:
    return re.search(r"(?i)\b(?:in |ו?ב-?)" + CITY + r"(?=[?.! ]*$)", place_text(text))


def resolve(db, request, force):
    from .graph import EXTRA, safe

    text = request.text.strip()
    prior = get(db)
    asking = prior.get("asking")
    follow = (
        prior
        and (asking or spending.last(db).get("kind") == "web")
        and re.search(FOLLOW, text)
    )
    if (
        asking
        and (re.fullmatch(CITIES, text) or text.startswith(("city ", "עיר ")))
        and re.fullmatch(CITY, text)
        and safe(text)
        and not re.search(web.CURRENT, text)
        and not re.search(r"(?i)^(?:cancel|no|hello|thanks|לא|ביטול|תודה|שלום)$", text)
    ):
        old = Query.model_validate(prior["query"])
        return old.model_copy(
            update=dict(city=re.sub(r"^(city |עיר )", "", text))
        ), True
    if follow:
        if not safe(text):
            return "Public topics only · נושא ציבורי בלבד", False
        old = Query.model_validate(prior["query"])
        city = location(text)
        when = re.search(WHEN, text)
        updates = dict(language=request.language)
        if city:
            updates["city"] = city
        if when:
            updates["when"] = when[0]
        if (
            not city
            and old.kind == "local"
            and ambiguous_place(re.sub(WHEN, " ", text))
        ):
            updates["city"] = ""
        elif not city and not when:
            updates["criteria"] = text
        return require_city(db, old.model_copy(update=updates))
    local = bool(re.search(LOCAL, text))
    comparison = bool(re.search(COMPARE, text))
    if comparison and not force and re.search(EXPLANATION, text) and safe(text):
        # Weather can be a concept in a definition, without a local forecast.
        subject = text
        if re.search(r"(?i)\bclimate\b|אקלים", text):
            subject = re.sub(r"(?i)\bweather\b|מזג (?:ה)?אוויר", "", text)
        if not any(
            re.search(pattern, subject)
            for pattern in (EVIDENCE, web.CURRENT, EXTRA, LOCAL, WHEN, CITIES)
        ):
            if prior:
                db.put("context/research", {})
            return None, False
    if not (
        force
        or comparison
        or local
        or re.search(web.CURRENT, text)
        or re.search(EXTRA, text)
    ):
        if prior:
            db.put("context/research", {})
        return None, False
    if not safe(text):
        return "Public topics only · נושא ציבורי בלבד", False
    if prior:
        db.put("context/research", {})
    if comparison:
        subjects = re.split(r"(?i)\s+(?:for|on|by|מבחינת|לפי)\s+", text, maxsplit=1)[0]
        if (
            len(re.findall(r"(?i)\b(?:vs\.?|versus|and)\b| מול |,| לעומת ", subjects))
            > 2
        ):
            return "Choose up to three options · אפשר לבחור עד שלוש אפשרויות", False
        return Query(kind="compare", topic=text, language=request.language), False
    if not local:
        return Query(kind="search", topic=text, language=request.language), False
    when = re.search(WHEN, text)
    topic = re.sub(WHEN, " ", text).strip(" ?.")
    city = location(topic)
    if city:
        topic = re.sub(
            rf"(?i)(?:{PLACE}|\bin |\bב-?)?" + re.escape(city),
            "",
            topic,
        ).strip()
    elif possible := ambiguous_place(topic):
        topic = (topic[: possible.start()] + topic[possible.end() :]).strip()
    elif enabled(db):
        city = db.get("preferences/research", {}).get("city", "")
    query = Query(
        topic=topic,
        kind="local",
        city=city,
        when=when[0] if when else "",
        language=request.language,
    )
    return require_city(db, query)


def require_city(db: Store, query: Query) -> tuple[Query | str, bool]:
    if query.kind == "local" and not query.city:
        if not enabled(db):
            return ("Include a city in your question · נא לציין עיר בשאלה", False)
        remember(db, query, asking=True)
        return (
            "באיזו עיר לחפש? אפשר לכתוב ״עיר״ ואת שמה."
            if query.language == "he"
            else "Which city should I check? Reply with “city” and its name."
        ), False
    return query, False


def offer_city(db, event, query):
    token = secrets.token_hex(8)
    he = query.language == "he"
    remember(db, query, offer=token, until=time.time() + 300)
    event["buttons"] = [
        [
            dict(
                text=("לזכור את " if he else "Remember ") + query.city,
                callback_data="/city save " + token,
            ),
            dict(
                text="רק הפעם" if he else "Just this time",
                callback_data="/city skip " + token,
            ),
        ]
    ]


def choose(db, event):
    action = re.fullmatch(r"/city (save|skip) ([a-f0-9]{16})", event["question"])
    data = get(db)
    if (
        mode(db) != "full"
        or not action
        or not event.get("callback")
        or not identity.current(db)
        or data.get("offer") != action[2]
        or data.get("until", 0) <= time.time()
    ):
        return "Expired · פג תוקף"
    query = Query.model_validate(data["query"])
    path = "context/research"
    docs = {path: {k: v for k, v in data.items() if k not in ("offer", "until")}}
    if action[1] == "save":
        docs["preferences/research"] = dict(city=query.city)
    if not db.commit_checked({path: key(data)}, docs):
        return "Expired · פג תוקף"
    return "Saved · נשמר" if action[1] == "save" else "Just this time · רק הפעם"

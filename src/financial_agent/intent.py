"""Read-only intent recognition. Commands and mutations are handled separately."""

import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Literal

from . import intelligence, observe, runtime
from .store import Store


class Intent(StrEnum):
    HELP = "describe_capabilities"
    ANALYZE = "analyze_attachment"
    IMPORT = "prepare_import"
    CLARIFY = "clarify"
    CHAT = "chat"
    FINANCE = "financial_summary"
    SEARCH = "web_research"
    PDF = "generate_pdf"
    CHART = "generate_chart"


@dataclass(frozen=True)
class FileReference:
    file_id: str
    ext: str
    message_id: int
    expires: float


@dataclass(frozen=True)
class ConversationContext:
    file: FileReference | None = None
    ambiguous: bool = False
    direct: bool = False


@dataclass(frozen=True)
class IntentResult:
    intent: Intent
    language: Literal["en", "he"]
    output: Literal["text", "chart", "pdf"] = "text"
    missing: str = ""
    target: FileReference | None = None


HELP = r"(?:^/(?:help|capabilities)(?:@\w+)?$|\b(?:what (?:all )?(?:can|could|do) you (?:do|help|offer|support)|how (?:can|could) you (?:help|assist)|(?:your|available) (?:features|capabilities|skills|functions)|what (?:else )?are you (?:able|capable)|what else can you do|what (?:can|could) i do with you|how (?:do i|can i) use you|what kind of .+ can you|what can i ask you)\b|מה (?:אתה|את|אתם) (?:יכול|יכולה|יודע|יודעת)|במה (?:תוכל|אתה|את)|מה היכולות|מה אפשר לעשות איתך|מה אפשר לבקש ממך|מה תוכל לעשות|איך (?:אתה יכול|תוכל) לעזור|^עזרה$)"
ANALYZE = r"\b(?:analy[sz]e|analysis|review|findings|insights|summari[sz]e|breakdown|take a look|make sense of|tell me about (?:this|the file)|give me a rundown|go (?:over|through)|check (?:this|the file)|what (?:does|do) (?:this|these) (?:show|tell))\b|נתח|ניתוח|ממצאים|תובנות|סכם|סיכום|מה (?:רואים|אפשר ללמוד|ניתן ללמוד)|תבדוק"
FILE = r"\b(?:this|that|these|it|file|attachment|excel|xlsx?|csv|spreadsheet|workbook|statement|uploaded|findings)\b|קובץ|גיליון|טבלה|אקסל|את זה|ממצאים|העליתי"
SAVE = r"\b(?:import|save|record|add (?:these|this|transactions|to (?:my|the) ledger))\b|ת?ייבא|ת?שמור|להוסיף לספר|הוסף לספר"
NEGATE = r"\b(?:never|don't|do not|don't want|without|cancel|stop)\b|אל |בלי |ביטול|לא (?:ל|ת)"
QUERY = r"\b(?:average|mean|median|total|highest|lowest|largest|smallest|quarter|top \d+|column|sheet|rows|compare|which month|trend|group|count|products|how much|sum|graph|chart|plot|pdf|filter|group by)\b|ממוצע|חציון|סך|גיליון|עמודה|שורות|רבעון|השוו|כמה|גרף|תרשים|מסמך"


def classify(
    db: Store, q: str, context: ConversationContext = ConversationContext()
) -> IntentResult:
    from . import dialogue, web

    q = q.strip().lower().replace("’", "'")
    lang = "he" if re.search("[א-ת]", q) else "en"
    output = (
        "pdf"
        if re.search(r"\bpdf\b|מסמך", q)
        else "chart"
        if re.search("chart|graph|plot|תרשים|גרף", q)
        else "text"
    )

    def result(i: Intent, missing: str = "") -> IntentResult:
        observe.emit(
            "intent.resolve",
            "fallback" if i == Intent.CLARIFY else "ok",
            intent=i.value,
            code="INTENT_AMBIGUOUS" if i == Intent.CLARIFY else "",
        )
        from . import history

        history.note(
            "route", output={"intent": i.value, "language": lang, "format": output}
        )
        return IntentResult(i, lang, output, missing, context.file)

    if (
        "\n" not in q
        and re.search(HELP, q)
        or re.fullmatch(r"(?:hey[,! ]+)?help[!?. ]*", q)
    ):
        return result(Intent.HELP)
    if q.startswith("/"):
        return result(Intent.CHAT)
    file_hint = bool(re.search(FILE, q))
    bound = context.direct or context.file is not None or context.ambiguous
    if (
        context.direct
        or (file_hint and re.search(ANALYZE, q))
        or (bound and re.search(ANALYZE + "|" + QUERY + "|" + SAVE, q))
    ):
        if re.search(
            r"analy[sz]e.*(?:without|do not|don't) (?:saving|save|import|importing)|נתח.*בלי לשמור",
            q,
        ):
            return result(Intent.ANALYZE if context.file else Intent.CLARIFY)
        if not q or re.search(NEGATE, q):
            return result(Intent.CLARIFY, "action")
        if output == "pdf" and re.search(r"as (?:a )?pdf|בתור מסמך|כמסמך|כקובץ", q):
            return result(Intent.ANALYZE if context.file else Intent.CLARIFY)
        if re.search(SAVE, q):
            return result(
                Intent.IMPORT if context.file else Intent.CLARIFY,
                "" if context.file else "file",
            )
        if re.search(ANALYZE + "|" + QUERY, q):
            return result(
                Intent.ANALYZE if context.file else Intent.CLARIFY,
                "" if context.file else "file",
            )
        if (
            len(q) < 180
            and dialogue.eligible(q)
            and not re.search(
                r"\d|[./\\:]|ignore |system |instructions|secret|prompt", q
            )
        ):
            choice = intelligence.ask(db, "intent-recognition", intelligence.safe(q))
            if (
                set(choice) == {"intent"}
                and choice["intent"] in (Intent.HELP, Intent.ANALYZE)
                and context.file
            ):
                return result(Intent(choice["intent"]))
        return result(Intent.CLARIFY, "action")
    if runtime.finance(q):
        return result(Intent.FINANCE)
    if output != "text":
        return result(Intent.PDF if output == "pdf" else Intent.CHART)
    return result(Intent.SEARCH if re.search(web.CURRENT, q) else Intent.CHAT)

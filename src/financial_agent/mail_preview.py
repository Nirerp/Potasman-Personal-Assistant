"""Plain-text Telegram review of the exact, already validated Gmail operation."""

import re

ACTIONS = {
    "create_draft": ("Save draft", "שמירת טיוטה"),
    "update_draft": ("Update draft", "עדכון טיוטה"),
    "send_message": ("Send email", "שליחת מייל"),
    "reply": ("Send reply", "שליחת תשובה"),
    "forward": ("Forward email", "העברת מייל"),
    "label_message": ("Add label", "הוספת תווית"),
    "unlabel_message": ("Remove label", "הסרת תווית"),
    "trash_message": ("Move to trash", "העברה לאשפה"),
}
# A subject must not inject a second header or reorder a recipient.
UNSAFE = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028-\u202e\u2066-\u2069]")


def render(name: str, account: str, args: dict, old: dict, he: bool) -> tuple[str, str]:
    title = ACTIONS[name][he]
    lines = [title]

    def header(en: str, hebrew: str, value: str) -> None:
        if value:
            if not isinstance(value, str) or UNSAFE.search(value):
                raise ValueError("Unsafe email header")
            lines.append(f"{hebrew if he else en} · {value}")

    header("Account", "חשבון", account)
    if (
        name in {"trash_message", "label_message", "unlabel_message", "update_draft"}
        and not (old.get("subject") or "").strip()
    ):
        excerpt = " ".join(
            (old.get("snippet") or old.get("plaintextBody") or "").split()
        )
        if not excerpt:
            raise ValueError("Unidentified target")
        header(
            "Original excerpt",
            "קטע מהמקור",
            excerpt[:120] + ("…" if len(excerpt) > 120 else ""),
        )
    if name == "update_draft":
        header("Original draft", "טיוטה מקורית", old.get("subject"))
    if old and name != "reply":
        header("From", "מאת", old.get("sender"))
    if args.get("to"):
        header("To", "אל", ", ".join(args["to"]))
    header("Subject", "נושא", args.get("subject") or old.get("subject"))
    if old:
        header("Date", "תאריך", old.get("date"))
    if args.get("labelIds"):
        header("Label", "תווית", ", ".join(args["labelIds"]))
    body = args.get("body") or args.get("forwardText")
    if body:
        lines.extend(["", body])
    if name == "forward":
        if not old.get("plaintextBody"):
            raise ValueError("Original unavailable")
        lines.extend(
            [
                "",
                "ההודעה המקורית שתועבר" if he else "Original message to forward",
                old["plaintextBody"],
            ]
        )
    lines.extend(["", "האישור בתוקף ל־5 דקות" if he else "Confirm within 5 minutes"])
    return title, "\n".join(lines)

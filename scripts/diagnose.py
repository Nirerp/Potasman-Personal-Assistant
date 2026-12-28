"""Read-only diagnostics. Keep raw API responses out of operator output."""

import argparse
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone

import google.auth
from google.auth.transport.requests import AuthorizedSession
from lifecycle import PROJECT

from financial_agent import telemetry
from financial_agent.telemetry import HEX, LOCAL
from financial_agent.telemetry import safe as safe


def query(session, query_filter: str):
    return telemetry.query(session, query_filter, PROJECT)


def spans(session, ident: str):
    return telemetry.spans(session, ident, PROJECT)


def window(
    at: str, since: str, now: datetime, minutes: int = 2
) -> tuple[datetime, datetime]:
    if at:
        t = datetime.fromisoformat(at)
        if t.tzinfo is None:
            t = t.replace(tzinfo=LOCAL)
        t = t.astimezone(timezone.utc)
        return t - timedelta(minutes=minutes), t + timedelta(minutes=minutes)
    m = re.fullmatch(r"([1-9][0-9]{0,3})([mhd])", since)
    if not m:
        raise ValueError("interval")
    delta = timedelta(minutes=int(m[1]) * {"m": 1, "h": 60, "d": 1440}[m[2]])
    if delta > timedelta(days=30):
        raise ValueError("interval")
    return now - delta, now


def telegram_candidate(row: dict) -> bool:
    return (
        row.get("route") == "telegram"
        and row.get("outcome") != "rejected"
        and "operation_id" in row
    )


def diagnose(session, mode: str, at: str, since: str, trace: str) -> dict:
    now = datetime.now(timezone.utc)
    if trace and not re.fullmatch(HEX, trace):
        raise ValueError
    for width in (2, 10):
        start, end = window(at, since, now, width)
        where = (
            f'trace="projects/{PROJECT}/traces/{trace}"'
            if trace
            else f'timestamp>="{start.isoformat()}" AND timestamp<="{end.isoformat()}"'
        )
        rows, partial = query(session, where)
        if trace or not at or any(telegram_candidate(x) for x in rows):
            break
    candidates = {x["operation_id"] for x in rows if telegram_candidate(x)}
    if at and candidates and not trace:
        matches, more = query(
            session,
            'timestamp>="'
            + start.isoformat()
            + '" AND jsonPayload.operation_id=('
            + " OR ".join('"' + x + '"' for x in sorted(candidates)[:10])
            + ")",
        )
        partial = partial or more or len(candidates) > 10
        rows = matches or rows
    if mode == "errors":
        rows = [
            x
            for x in rows
            if x.get("outcome") in {"failed", "stalled", "retry", "review", "fallback"}
        ]
    ids = list(
        dict.fromkeys(
            x["trace"] for x in rows if "trace" in x and x.get("outcome") != "rejected"
        )
    )
    selected = [trace] if trace else ids[:5]
    result = {
        "partial": partial or len(ids) > 5,
        "telegram_candidates": len(candidates),
        "events": list(reversed(rows)) if mode != "traces" else [],
        "traces": {},
    }
    if mode != "errors":
        for ident in selected:
            try:
                history = spans(session, ident)
                result["traces"][ident] = history or "No retained application spans"
            except Exception:
                result["traces"][ident] = "Trace unavailable"
                result["partial"] = True
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["diagnose", "errors", "traces"])
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    try:
        creds, _ = google.auth.default(
            scopes=["https://www.googleapis.com/auth/cloud-platform.read-only"]
        )
        with AuthorizedSession(creds) as session:
            result = diagnose(
                session,
                args.mode,
                os.getenv("AT", ""),
                os.getenv("SINCE") or "30m",
                os.getenv("TRACE", ""),
            )
    except ValueError:
        print("Invalid time, interval, trace or response format.", file=sys.stderr)
        return 2
    except Exception:
        print(
            "Diagnostics unavailable. Check ADC, viewer access and connectivity.",
            file=sys.stderr,
        )
        return 1
    if args.json or os.getenv("JSON") == "1":
        print(json.dumps(result))
        return 0
    print(
        "Telegram candidates",
        result["telegram_candidates"],
        "· partial results" if result["partial"] else "",
    )
    if not result["events"] and not result["traces"]:
        print("No matching evidence.")
    for row in result["events"]:
        print(" ".join(f"{k}={v}" for k, v in row.items()))
    for ident, items in result["traces"].items():
        print("Trace", ident)
        if isinstance(items, str):
            print(items)
        else:
            for item in items:
                print(
                    " ",
                    item["time"],
                    item["stage"],
                    item["duration_ms"],
                    "ms",
                    item["span"],
                    "parent",
                    item["parent"],
                )
    return 0


if __name__ == "__main__":
    sys.exit(main())

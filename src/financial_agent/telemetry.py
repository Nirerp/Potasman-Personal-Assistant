"""Read-only projection shared by the CLI and the authenticated dashboard."""

import re
from datetime import datetime
from zoneinfo import ZoneInfo

from .observe import CODES, COUNTS, LABELS, OUTCOMES, STAGES
from .runtime import SKILLS

LOCAL = ZoneInfo("Asia/Jerusalem")
BASE = 'resource.type="cloud_run_revision" AND resource.labels.service_name=~"^financial-(api|portal|worker)$"'
FILTER = (
    BASE
    + ' AND ((log_id("run.googleapis.com/stdout") AND jsonPayload.schema="financial.v1") OR (log_id("run.googleapis.com/requests") AND httpRequest.status>=500))'
)
HEX = r"[a-f0-9]{32}"


def safe(item: dict) -> dict:
    data = item.get("jsonPayload", {})
    labels = item.get("resource", {}).get("labels", {})
    ts = datetime.fromisoformat(item["timestamp"])
    result = {"time": ts.astimezone(LOCAL).isoformat(timespec="milliseconds")}
    for key, pattern, val in (
        ("operation_id", HEX, data.get("operation_id")),
        ("trace", HEX, item.get("trace", "").split("/")[-1]),
        (
            "revision",
            r"financial-(worker|api|portal)-[a-z0-9-]+",
            labels.get("revision_name"),
        ),
        ("fingerprint", r"[0-9a-f]{16}", data.get("fingerprint")),
        ("location", r"[a-z_]+\.py:[\w<>]+:\d+", data.get("location")),
    ):
        if isinstance(val, str) and re.fullmatch(pattern, val):
            result[key] = val
    choices = {
        "stage": STAGES,
        "skill": set(SKILLS),
        "outcome": OUTCOMES,
        "error_code": CODES,
        "route": {
            "telegram",
            "buy",
            "work",
            "tick",
            "home",
            "upload",
            "report",
            "fetch",
            "status",
            "results",
        },
        **LABELS,
    }
    for key, options in choices.items():
        if isinstance(data.get(key), str) and data[key] in options:
            result[key] = data[key]
    for k in COUNTS:
        if type(data.get(k)) is int:
            result[k] = data[k]
    if item.get("severity") in ("INFO", "WARNING", "ERROR", "CRITICAL"):
        result["severity"] = item["severity"]
    status = item.get("httpRequest", {}).get("status")
    if type(status) is int:
        result.update(
            stage="platform", outcome="failed", status=status, severity="ERROR"
        )
    return result


def query(session, query_filter: str, project: str) -> tuple[list, bool]:
    body = {
        "resourceNames": ["projects/" + project],
        "filter": FILTER + " AND " + query_filter,
        "pageSize": 500,
        "orderBy": "timestamp desc",
    }
    rows = []
    for _ in range(6):
        response = session.post(
            "https://logging.googleapis.com/v2/entries:list", json=body, timeout=15
        )
        response.raise_for_status()
        page = response.json()
        rows.extend(safe(x) for x in page.get("entries", []))
        if not page.get("nextPageToken"):
            return rows, False
        body["pageToken"] = page["nextPageToken"]
    return rows, True


def spans(session, ident: str, project: str) -> list:
    if not re.fullmatch(HEX, ident):
        raise ValueError
    response = session.get(
        f"https://cloudtrace.googleapis.com/v1/projects/{project}/traces/{ident}",
        timeout=12,
    )
    if response.status_code == 404:
        return []
    response.raise_for_status()
    items = []
    for span in response.json().get("spans", []):
        if span["name"] not in STAGES:
            continue
        start = datetime.fromisoformat(span["startTime"])
        elapsed = datetime.fromisoformat(span["endTime"]) - start
        items.append(
            dict(
                time=start.astimezone(LOCAL).isoformat(timespec="milliseconds"),
                stage=span["name"],
                duration_ms=round(elapsed.total_seconds() * 1000),
                span=int(span["spanId"]),
                parent=int(span.get("parentSpanId", 0)),
            )
        )
    return sorted(items, key=lambda s: s["time"])

"""Owner archive and short-lived previews. Never retain a preview file."""

import hashlib
import re
import time
from decimal import Decimal
from typing import Callable, Literal

from fastapi import APIRouter, Depends, Form, HTTPException, UploadFile

from . import access, statements
from .dashboard import private, status
from .finance_ui import period as billing_period
from .statements import DEFAULT_ALIAS as ALIAS
from .store import Store, key


def router(store: Callable[[], Store], upload: Callable) -> APIRouter:
    api = APIRouter(prefix="/v1/dashboard", dependencies=[Depends(private)])

    @api.get("/reports")
    def reports(month: str):
        start, end = map(str, billing_period(month))
        items = []
        db = store()
        for ident in db.report_ids():
            if not re.fullmatch("[a-f0-9]{32}", ident):
                continue
            r = db.get("reports/" + ident)
            if not r:
                continue
            if (
                r["start"] <= end
                and r["end"] >= start
                and (
                    db.get("documents/" + ident, {}).get("kind") == "financial"
                    or db.size("reports/" + ident + ".pdf")
                )
            ):
                items.append(
                    dict(
                        id=ident,
                        title="Spending report",
                        period=r["start"] + " – " + r["end"],
                    )
                )
        return dict(
            **status(), reports=sorted(items, key=lambda r: r["period"], reverse=True)
        )

    @api.get("/statements")
    def coverage(month: str):
        billing_period(month)
        items = [
            dict(
                provider=s["provider"], period=month, verified=s.get("verified", False)
            )
            for s in store().all("statements")
            if s["period"] == month
        ]
        return dict(**status(), statements=items)

    @api.get("/jobs/{ident}")
    def progress(ident: str):
        if not re.fullmatch("[a-f0-9]{32}", ident):
            raise HTTPException(404)
        job = store().get("events/" + ident, {})
        if job.get("type") not in ("report", "statement"):
            raise HTTPException(404)
        if (
            job["type"] == "statement"
            and job["status"] == "review"
            and job.get("error") == statements.StatementConflict.__name__
        ):
            return {"status": "review", "reason": "statement_conflict"}
        return {"status": job["status"]}

    def inputs(
        file: UploadFile,
        provider: Literal["isracard", "leumi"] = Form(),
        period: str = Form(),
        control: str = Form(""),
    ):
        access.require_running()
        billing_period(period)
        if control and not re.fullmatch(r"-?[0-9]{1,10}(?:\.[0-9]{1,2})?", control):
            raise HTTPException(422)
        total = int(Decimal(control) * 100) if control else None
        data = file.file.read(10_000_001)
        ext = (file.filename or "").lower().split(".")[-1]
        if len(data) > 10_000_000 or ext not in ("csv", "xlsx", "xls", "pdf"):
            raise HTTPException(422)
        digest = key(provider, period, total, ext, hashlib.sha256(data).hexdigest())
        return file, data, ext, provider, period, total, digest

    @api.post("/preview")
    def preview(values=Depends(inputs)):
        _, data, ext, provider, period, total, digest = values
        try:
            rows = statements.parse(data, ext, provider, period, ALIAS)
        except Exception as exc:
            raise HTTPException(422, "Unable to verify all rows") from exc
        net = sum(r["amount"] for r in rows)
        if total is not None and total != net:
            raise HTTPException(422, "Control total mismatch")
        try:
            statements.check_statement(store(), rows, provider, period, ALIAS)
        except statements.StatementConflict as exc:
            raise HTTPException(409, "statement_conflict") from exc
        store().put("previews/" + digest, {"expires": time.time() + 900})
        return dict(key=digest, total=net, count=len(rows))

    @api.post("/confirm")
    def confirm(key: str = Form(), values=Depends(inputs)):
        file, _, _, provider, period, total, digest = values
        if (
            key != digest
            or store().get("previews/" + digest, {}).get("expires", 0) <= time.time()
        ):
            raise HTTPException(409, "Preview again")
        file.file.seek(0)
        return upload(file, provider, period, ALIAS, total)

    return api

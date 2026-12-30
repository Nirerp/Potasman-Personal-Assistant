"""User-delegated Google grants. No credential or OAuth URL enters a transcript."""

import base64
import hashlib
import json
import os
import re
import secrets
import time
from urllib.parse import urlencode

import httpx
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse
from google.auth.transport.requests import Request as GoogleRequest
from google.oauth2 import id_token

from . import access, identity, observe
from .store import Store, key

BASE = "https://oauth2.googleapis.com/"
SCOPE = "https://www.googleapis.com/auth/"
SCOPES = {
    "gmail": {SCOPE + "gmail.modify"},
    "calendar": {
        SCOPE + "calendar.events",
        SCOPE + "calendar.calendarlist.readonly",
        SCOPE + "calendar.events.freebusy",
    },
}
PATH = "google/link"
RESUME = "google/resume"
PRIVATE = "google/session"
TTL = 900
HEADERS = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",
}


def allowed(db: Store) -> bool:
    return os.getenv("GOOGLE_ROLLOUT") in (
        {"owner", "family"} if not db.context else {"family"}
    ) and identity.current(db)


def enc(value: bytes) -> str:
    return base64.b64encode(value).decode()


def wrap(db: Store, purpose: str, data: bytes, decrypt: bool = False) -> bytes:
    method = "decrypt" if decrypt else "encrypt"
    url = (
        "https://cloudkms.googleapis.com/v1/" + os.environ["GOOGLE_KEY"] + ":" + method
    )
    with access.session() as client:
        resp = client.post(
            url,
            json={
                "ciphertext" if decrypt else "plaintext": enc(data),
                "additionalAuthenticatedData": enc((db.owner + ":" + purpose).encode()),
            },
            timeout=8,
        )
        resp.raise_for_status()
        return base64.b64decode(resp.json()["plaintext" if decrypt else "ciphertext"])


def seal(db: Store, purpose: str, value: dict) -> dict:
    secret = AESGCM.generate_key(bit_length=256)
    nonce = secrets.token_bytes(12)
    data = AESGCM(secret).encrypt(
        nonce, json.dumps(value, ensure_ascii=False).encode(), purpose.encode()
    )
    if len(data) > 500000:
        raise ValueError("private payload too large")
    return {"box": enc(nonce + data), "wrapped": enc(wrap(db, purpose, secret))}


def unseal(db: Store, purpose: str, value: dict) -> dict:
    secret = wrap(db, purpose, base64.b64decode(value["wrapped"]), True)
    data = base64.b64decode(value["box"])
    return json.loads(AESGCM(secret).decrypt(data[:12], data[12:], purpose.encode()))


def generation(db: Store) -> int:
    return db.context.epoch if db.context else 0


def link(db: Store) -> dict:
    row = db.get(PATH, {})
    if row.get("epoch") != generation(db) or not allowed(db):
        return {}
    return row


class InvalidGrant(PermissionError):
    """Google rejected the supplied OAuth grant."""


class GrantExpired(PermissionError):
    """Google rejected the refresh token before the requested operation."""

    def __init__(self, service: str):
        self.service = service
        super().__init__("grant expired")


def token(**fields) -> dict:
    response = httpx.post(
        BASE + "token",
        data=dict(
            client_id=os.environ["GOOGLE_CLIENT_ID"],
            client_secret=os.environ["GOOGLE_CLIENT_SECRET"],
            **fields,
        ),
        timeout=12,
    )
    if response.status_code == 400 and response.json().get("error") == "invalid_grant":
        raise InvalidGrant("grant expired")
    response.raise_for_status()
    return response.json()


def bearer(db: Store, service: str, version: str) -> str:
    row = link(db)
    if (
        not version
        or row.get("version") != version
        or service not in row.get("services", [])
    ):
        raise PermissionError("connect service")
    grant = unseal(db, "grant", row["grant"])
    try:
        result = token(grant_type="refresh_token", refresh_token=grant["refresh"])
    except InvalidGrant:
        disconnect(db, expected=row)
        raise GrantExpired(service) from None
    if link(db).get("version") != version:
        raise PermissionError("revoked")
    return result["access_token"]


def revoke(db: Store) -> None:
    for path in db.keys("revocations"):
        grant = unseal(db, "grant", db.get(path))
        response = httpx.post(
            BASE + "revoke", data={"token": grant["refresh"]}, timeout=10
        )
        if (
            response.status_code != 400
            or response.json().get("error") != "invalid_token"
        ):
            response.raise_for_status()
        db.delete(path)


def disconnect(db: Store, *, expected: dict | None = None) -> None:
    row = db.get(PATH, {}) if expected is None else expected
    pair = db.get("google/pair")
    if expected is not None and pair:
        raise PermissionError("pairing in progress")
    pending = pair or {}
    docs = {
        "context/briefing": {},
        RESUME: {},
        PRIVATE: {},
        PATH: {},
        "google/pair": {},
        "google/flow": {},
    }
    bindings = db.registry_root.get("system/google_subjects", {})
    if bindings.get(pending.get("subject"), db.owner) != db.owner:
        pending = {}
    for item in (row, pending):
        if item.get("grant"):
            docs["revocations/" + item["version"]] = item["grant"]
    docs.update({"google/check": {}, "google/mode": {}})
    if expected is None:
        db.commit(docs)
    else:
        # A late refresh failure must not disconnect a replacement account.
        docs.pop("google/mode")
        if not db.commit_checked({PATH: key(row), "google/pair": key(pair)}, docs):
            raise PermissionError("connection changed")
    if row.get("subject"):
        release_subject(db, row["subject"])
    revoke(db)


def release_subject(db: Store, subject: str) -> None:
    def release(data):
        if data.get(subject) == db.owner:
            del data[subject]

    db.registry_root.update_atomic("system/google_subjects", release)


def start(db: Store, service: str, *, bot: str = "", task: str = "") -> str:
    return choices(db, [service], bot=bot, task=task)[service]


def choices(
    db: Store,
    services: list[str],
    *,
    bot: str,
    task: str = "",
    resume: dict | None = None,
    he: bool = False,
) -> dict[str, str]:
    """The first button used consumes all sibling tickets in one transaction."""
    if not allowed(db) or not services or not set(services) <= SCOPES.keys():
        raise PermissionError
    if db.get("google/pair") or db.keys("revocations"):
        raise ValueError("finish pending connection")
    current = link(db).get("services", [])
    tickets = {name: secrets.token_urlsafe(32) for name in services}
    options = {
        key(ticket): sorted(set(current) | {name}) for name, ticket in tickets.items()
    }
    expires = time.time() + 600
    if task:
        resume = dict(
            body=seal(db, "resume", {"q": task}),
            expires=time.time() + TTL,
            session=identity.session(db),
        )
    flow = dict(
        bot=bot, he=he, resume=resume or {}, epoch=generation(db), expires=expires
    )
    if len(options) == 1:
        flow["ticket"], flow["services"] = next(iter(options.items()))
    else:
        flow["options"] = options
    for digest in options:
        db.registry_root.put(
            "google_tickets/" + digest, dict(uid=db.owner, expires=expires)
        )
    db.put("google/flow", flow)
    return {
        name: os.environ["GOOGLE_URL"] + "/connect?ticket=" + ticket
        for name, ticket in tickets.items()
    }


def lookup(root: Store, code: str) -> Store:
    path = "google_tickets/" + key(code)
    row = root.get(path, {})
    if row.get("expires", 0) <= time.time():
        raise PermissionError
    db = root if row["uid"] == root.owner else identity.member(root, row["uid"])
    if not db or not allowed(db):
        raise PermissionError
    return db


def authorize(root: Store, ticket: str) -> RedirectResponse:
    db = lookup(root, ticket)
    verifier = secrets.token_urlsafe(48)
    state = secrets.token_urlsafe(32)
    cookie = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(24)
    epoch = generation(db)
    wrapped = seal(db, "pkce", {"verifier": verifier})

    def begin(row):
        if "options" in row:
            row["ticket"] = key(ticket)
            row["services"] = row.pop("options").get(key(ticket))
            if not row["services"]:
                raise PermissionError
        if (
            row.get("ticket") != key(ticket)
            or row["epoch"] != epoch
            or row["expires"] <= time.time()
        ):
            raise PermissionError
        del row["ticket"]
        row.update(state=key(state), nonce=nonce, cookie=key(cookie), pkce=wrapped)
        return row

    flow = db.update_atomic("google/flow", begin)
    root.put(
        "google_tickets/" + key(state), dict(uid=db.owner, expires=flow["expires"])
    )
    scopes = {"openid", "email"}.union(*(SCOPES[k] for k in flow["services"]))
    query = urlencode(
        dict(
            client_id=os.environ["GOOGLE_CLIENT_ID"],
            redirect_uri=os.environ["GOOGLE_URL"] + "/callback",
            response_type="code",
            scope=" ".join(sorted(scopes)),
            access_type="offline",
            prompt="select_account consent",
            state=state,
            nonce=nonce,
            code_challenge_method="S256",
            code_challenge=base64.urlsafe_b64encode(
                hashlib.sha256(verifier.encode()).digest()
            )
            .decode()
            .rstrip("="),
        )
    )
    response = RedirectResponse(
        "https://accounts.google.com/o/oauth2/v2/auth?" + query, headers=HEADERS
    )
    response.set_cookie(
        "__Host-flow", cookie, secure=True, httponly=True, samesite="lax", max_age=600
    )
    return response


def callback(root: Store, state: str, cookie: str, code: str) -> str | HTMLResponse:
    db = lookup(root, state)
    epoch = generation(db)

    def consume(row):
        if (
            row.get("state") != key(state)
            or row["cookie"] != key(cookie)
            or row["epoch"] != epoch
            or row["expires"] <= time.time()
        ):
            raise PermissionError
        row.pop("state")
        return row

    flow = db.update_atomic("google/flow", consume)
    result = token(
        grant_type="authorization_code",
        code=code,
        redirect_uri=os.environ["GOOGLE_URL"] + "/callback",
        code_verifier=unseal(db, "pkce", flow["pkce"])["verifier"],
    )
    claims = id_token.verify_oauth2_token(
        result["id_token"], GoogleRequest(), os.environ["GOOGLE_CLIENT_ID"]
    )
    if (
        claims.get("nonce") != flow["nonce"]
        or claims.get("hd")
        or not claims.get("email_verified")
    ):
        raise PermissionError
    subject = key("google", claims["sub"])
    if link(db).get("subject", subject) != subject or not allowed(db):
        raise PermissionError
    granted = set(result["scope"].split())
    if not all(SCOPES[k] <= granted for k in flow["services"]):
        raise PermissionError
    pin = secrets.token_hex(16)
    grant = seal(
        db, "grant", dict(refresh=result["refresh_token"], email=claims["email"])
    )
    if not allowed(db) or db.get("google/flow", {}).get("nonce") != flow["nonce"]:
        raise PermissionError
    db.put(
        "google/pair",
        dict(
            pin=key(pin),
            he=flow.get("he", False),
            resume=flow.get("resume", {}),
            expires=flow["expires"],
            epoch=epoch,
            grant=grant,
            subject=subject,
            services=flow["services"],
            version=secrets.token_hex(12),
        ),
    )
    if not allowed(db) or db.get("google/flow", {}).get("nonce") != flow["nonce"]:
        db.update_atomic(
            "google/pair",
            lambda data: data.clear() if data.get("pin") == key(pin) else None,
        )
        raise PermissionError
    if flow.get("bot"):
        from .google_return import page

        return page(flow["bot"], pin, HEADERS)
    return (
        "Return to your own Telegram chat. Never share this code. Send this command there to review the account:\n/google pair "
        + pin
    )


def confirm(db: Store, version: str) -> bool:
    pair = db.get("google/pair", {})
    if (
        not allowed(db)
        or pair.get("version") != version
        or pair["expires"] <= time.time()
        or pair["epoch"] != generation(db)
        or not pair.get("review")
    ):
        return False

    def bind(data):
        return data.setdefault(pair["subject"], db.owner) == db.owner

    if not db.registry_root.update_atomic("system/google_subjects", bind):
        return False
    previous = link(db)
    linked = {k: pair[k] for k in ("subject", "grant", "services", "epoch", "version")}
    if previous.get("subject") == pair["subject"] and "ai" in previous:
        linked["ai"] = previous["ai"]
    db.commit(
        {
            RESUME: dict(pair["resume"], version=version) if pair.get("resume") else {},
            PATH: linked,
            "google/pair": {},
            "google/flow": {},
            "google/check": {},
            PRIVATE: {},
        }
    )
    return True


def clean(db: Store) -> None:
    for receipt in db.keys("google_actions"):
        if db.get(receipt, {}).get("created", 0) < time.time() - 86400:
            db.delete(receipt)
    for path in ("google/flow", "google/pair", "google/check", PRIVATE, RESUME):
        if db.get(path, {}).get("expires", float("inf")) <= time.time():
            db.delete(path)
    if not db.context:
        for path in db.keys("google_tickets"):
            if db.get(path, {}).get("expires", 0) <= time.time():
                db.delete(path)
    revoke(db)


def router(store) -> APIRouter:
    routes = APIRouter()

    @routes.get("/connect")
    @routes.get("/callback")
    def handle(request: Request):
        try:
            q = request.query_params
            param = "ticket" if request.url.path == "/connect" else "state"
            if not re.fullmatch("[a-zA-Z0-9_-]{43}", q.get(param, "")):
                raise PermissionError
            access.require_running()
            if request.url.path == "/connect":
                return authorize(store(), q["ticket"])
            if q.get("error") == "access_denied":
                return PlainTextResponse(
                    "Sign-in cancelled. Return to Telegram to try again. · החיבור בוטל. חזרו לטלגרם כדי לנסות שוב.",
                    headers=HEADERS,
                    status_code=400,
                )
            result = callback(
                store(), q["state"], request.cookies["__Host-flow"], q["code"]
            )
            if isinstance(result, HTMLResponse):
                return result
            return PlainTextResponse(result, headers=HEADERS)
        except Exception:
            observe.emit("google.connect", "failed", code="INTERNAL_ERROR")
            return PlainTextResponse(
                "Connection unavailable or expired. Return to Telegram and use /connect.",
                status_code=400,
                headers=HEADERS,
            )

    return routes

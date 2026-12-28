"""Owner verification and a fail-closed guard for portal mutations."""

import os
from functools import lru_cache

import google.auth
import jwt
from fastapi import HTTPException
from google.auth.transport.requests import AuthorizedSession


@lru_cache
def keys() -> jwt.PyJWKClient:
    return jwt.PyJWKClient(
        "https://www.gstatic.com/iap/verify/public_key-jwk", timeout=5
    )


def verify(token: str) -> None:
    try:
        if not token or not os.getenv("IAP_AUDIENCE"):
            raise ValueError
        key = keys().get_signing_key_from_jwt(token)
        claims = jwt.decode(
            token,
            key.key,
            algorithms=["ES256"],
            audience=os.environ["IAP_AUDIENCE"],
            issuer="https://cloud.google.com/iap",
            options={"require": ["iat", "exp", "sub", "email"]},
        )
        if claims["email"].casefold() != os.environ["PORTAL_EMAIL"].casefold():
            raise ValueError
    except (jwt.PyJWTError, KeyError, ValueError, AttributeError) as exc:
        raise HTTPException(403) from exc


def session() -> AuthorizedSession:
    return AuthorizedSession(
        google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])[
            0
        ]
    )


def location() -> str:
    return f"projects/{os.environ['PROJECT_ID']}/locations/{os.getenv('GCP_REGION', 'europe-west1')}"


def queue(client) -> dict:
    response = client.get(
        f"https://cloudtasks.googleapis.com/v2/{location()}/queues/financial", timeout=4
    )
    response.raise_for_status()
    return response.json()


def require_running() -> None:
    if not os.getenv("PROJECT_ID"):
        return
    try:
        with session() as client:
            running = queue(client).get("state") == "RUNNING"
    except Exception as exc:
        raise HTTPException(503, "Assistant status unavailable") from exc
    if not running:
        raise HTTPException(409, "Assistant paused")

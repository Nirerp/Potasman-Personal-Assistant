import time
from contextlib import nullcontext
from types import SimpleNamespace

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import HTTPException

from financial_agent import access


def test_signed_owner(monkeypatch):
    key = ec.generate_private_key(ec.SECP256R1())
    monkeypatch.setenv("IAP_AUDIENCE", "test")
    monkeypatch.setenv("PORTAL_EMAIL", "owner@example.org")
    monkeypatch.setattr(
        access,
        "keys",
        lambda: SimpleNamespace(
            get_signing_key_from_jwt=lambda _: SimpleNamespace(key=key.public_key())
        ),
    )
    claims = dict(
        aud="test",
        iss="https://cloud.google.com/iap",
        sub="test",
        email="owner@example.org",
        iat=int(time.time()),
        exp=int(time.time()) + 300,
    )
    access.verify(jwt.encode(claims, key, algorithm="ES256"))
    for change in [dict(email="other@example.org"), dict(aud="wrong"), dict(exp=1)]:
        with pytest.raises(HTTPException):
            access.verify(jwt.encode({**claims, **change}, key, algorithm="ES256"))
    with pytest.raises(HTTPException):
        access.verify("")


def test_pause(monkeypatch):
    monkeypatch.setenv("PROJECT_ID", "synthetic")
    monkeypatch.setattr(access, "session", lambda: nullcontext())
    monkeypatch.setattr(access, "queue", lambda _: {"state": "PAUSED"})
    with pytest.raises(HTTPException) as exc:
        access.require_running()
    assert exc.value.status_code == 409
    monkeypatch.setattr(access, "queue", lambda _: {"state": "RUNNING"})
    access.require_running()

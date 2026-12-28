"""Configure a new personal bot. Run from the repository root."""

import getpass
import json
import os
import re
import secrets
import subprocess
import sys
from pathlib import Path

import httpx


def save_pairing(path: Path, chat: str) -> None:
    with os.fdopen(
        os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w"
    ) as f:
        json.dump({"telegram_chat": chat}, f)


def create_bot_secrets(cloud, token: str, secret: str) -> None:
    names = cloud("secrets", "list", "--format=value(name)").splitlines()
    existing = {name.rsplit("/", 1)[-1] for name in names}
    if existing.intersection({"telegram-secret", "telegram-token"}):
        raise SystemExit(
            "Telegram credentials already exist. See the pairing recovery guide."
        )
    for name, value in [("telegram-secret", secret), ("telegram-token", token)]:
        cloud(
            "secrets",
            "create",
            name,
            "--replication-policy=automatic",
            "--data-file=-",
            data=value,
        )


def main(project):
    pairing = Path("terraform/owner.auto.tfvars.json")
    if pairing.exists():
        raise SystemExit(
            "Owner configuration already exists. Review it before pairing."
        )

    def cloud(*args, data=None):
        return subprocess.run(
            ["gcloud", *args, "--project", project],
            input=data,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()

    def bot(action, **params):
        try:
            res = httpx.post(
                f"https://api.telegram.org/bot{token}/{action}", json=params, timeout=15
            )
            res.raise_for_status()
            return res.json()["result"]
        except Exception:
            raise SystemExit(
                f"Telegram {action} failed. Check token and connectivity."
            ) from None

    token = getpass.getpass("New bot token (hidden) > ").strip()
    if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token):
        raise SystemExit("Invalid token")
    if bot("getWebhookInfo")["url"]:
        raise SystemExit("Use a new bot without an existing webhook.")
    code = secrets.token_hex(8)
    input(
        f"Send /start {code} privately to @{bot('getMe')['username']} and press Enter. "
    )
    matches = [
        u["message"]
        for u in bot("getUpdates", allowed_updates=["message"])
        if u.get("message", {}).get("text") == "/start " + code
    ]
    if (
        len(matches) != 1
        or matches[0]["chat"]["type"] != "private"
        or matches[0]["chat"]["id"] != matches[0]["from"]["id"]
    ):
        raise SystemExit("Private pairing failed. Run again.")
    chat = str(matches[0]["chat"]["id"])
    secret = secrets.token_hex(32)
    create_bot_secrets(cloud, token, secret)
    save_pairing(pairing, chat)
    env = dict(os.environ, TF_VAR_project=project)
    tf = ["terraform", "-chdir=terraform"]
    subprocess.run([*tf, "apply"], env=env, check=True)
    url = cloud(
        "run",
        "services",
        "describe",
        "financial-api",
        "--region=" + os.getenv("GCP_REGION", "europe-west1"),
        "--format=value(status.url)",
    )
    if not bot(
        "setWebhook",
        url=url + "/v1/webhooks/telegram",
        secret_token=secret,
        allowed_updates=["message", "callback_query"],
        drop_pending_updates=True,
    ):
        raise SystemExit("Webhook registration failed.")
    print("Paired. Back up the private owner configuration alongside the state.")


if __name__ == "__main__":
    main(sys.argv[1])

import json
import stat

import pytest

from scripts.telegram import save_pairing


def test_private_pairing_is_preserved(tmp_path):
    path = tmp_path / "owner.auto.tfvars.json"
    save_pairing(path, "123")
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert json.loads(path.read_text()) == {"telegram_chat": "123"}
    with pytest.raises(FileExistsError):
        save_pairing(path, "456")


@pytest.mark.parametrize(
    "existing", ["telegram-secret", "projects/example/secrets/telegram-token"]
)
def test_existing_bot_credentials_are_never_changed(existing):
    from scripts.telegram import create_bot_secrets

    def cloud(*args, data=None):
        assert args[:2] == ("secrets", "list")
        return existing

    with pytest.raises(SystemExit, match="already"):
        create_bot_secrets(cloud, "fake-token", "fake-secret")


def test_fresh_pairing_only_creates_secrets():
    from scripts.telegram import create_bot_secrets

    created = {}

    def cloud(*args, data=None):
        if args[:2] == ("secrets", "list"):
            return "unrelated"
        assert args[:2] == ("secrets", "create")
        assert "--data-file=-" in args and data not in args
        created[args[2]] = data

    create_bot_secrets(cloud, "fake-token", "fake-secret")
    assert created == {"telegram-secret": "fake-secret", "telegram-token": "fake-token"}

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

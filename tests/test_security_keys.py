import os

import pytest
from cryptography.fernet import Fernet

from oni.security import Vault, _KEYRING_ACCOUNT


class FakeKeyring:
    def __init__(self, values=None, fail_get=False, fail_set=False):
        self.values = dict(values or {})
        self.fail_get = fail_get
        self.fail_set = fail_set
        self.service = None

    def get_password(self, service, key):
        self.service = service
        if self.fail_get:
            raise RuntimeError("keyring unavailable")
        return self.values.get(key)

    def set_password(self, service, key, value):
        self.service = service
        if self.fail_set:
            raise RuntimeError("keyring unavailable")
        self.values[key] = value


def test_environment_key_wins_over_keyring_and_file(monkeypatch, tmp_path):
    env_key = Fernet.generate_key()
    stored_key = Fernet.generate_key()
    legacy_key = Fernet.generate_key()
    fake = FakeKeyring({_KEYRING_ACCOUNT: stored_key.decode()})
    key_file = tmp_path / ".key"
    key_file.write_bytes(legacy_key)
    monkeypatch.setenv("ONI_ENCRYPTION_KEY", env_key.decode())

    vault = Vault(key_file=str(key_file), use_keyring=True, keyring_backend=fake)

    assert vault.key_source == "environment"
    assert vault.decrypt(Vault(key=env_key).encrypt(b"value")) == b"value"
    assert fake.values[_KEYRING_ACCOUNT].encode() == stored_key


def test_generated_key_is_stored_in_keyring_not_file(tmp_path):
    fake = FakeKeyring()
    key_file = tmp_path / "artifacts" / ".key"

    vault = Vault(key_file=str(key_file), use_keyring=True, keyring_backend=fake)

    assert vault.key_source == "keyring-generated"
    assert not key_file.exists()
    assert _KEYRING_ACCOUNT in fake.values
    token = vault.encrypt(b"secret")
    second = Vault(key_file=str(key_file), use_keyring=True, keyring_backend=fake)
    assert second.key_source == "keyring"
    assert second.decrypt(token) == b"secret"
    assert fake.service == os.environ.get("ONI_KEYRING_SERVICE", "ONI")


def test_legacy_key_file_is_imported_without_losing_data(tmp_path):
    key = Fernet.generate_key()
    key_file = tmp_path / ".key"
    key_file.write_bytes(key)
    token = Vault(key=key).encrypt(b"legacy")
    fake = FakeKeyring()

    vault = Vault(key_file=str(key_file), use_keyring=True, keyring_backend=fake)

    assert vault.key_source == "key-file-migrated-to-keyring"
    assert fake.values[_KEYRING_ACCOUNT].encode() == key
    assert vault.decrypt(token) == b"legacy"
    assert key_file.exists()


def test_keyring_key_wins_over_legacy_file(tmp_path):
    new_key = Fernet.generate_key()
    old_key = Fernet.generate_key()
    key_file = tmp_path / ".key"
    key_file.write_bytes(old_key)
    fake = FakeKeyring({_KEYRING_ACCOUNT: new_key.decode()})
    token = Vault(key=new_key).encrypt(b"new")

    vault = Vault(key_file=str(key_file), use_keyring=True, keyring_backend=fake)

    assert vault.key_source == "keyring"
    assert vault.decrypt(token) == b"new"
    assert fake.values[_KEYRING_ACCOUNT].encode() == new_key


def test_invalid_keyring_key_is_rejected():
    fake = FakeKeyring({_KEYRING_ACCOUNT: "not-a-fernet-key"})
    with pytest.raises(ValueError, match="invalid Fernet key"):
        Vault(use_keyring=True, keyring_backend=fake)


def test_file_fallback_when_keyring_operations_fail(tmp_path):
    fake = FakeKeyring(fail_get=True, fail_set=True)
    key_file = tmp_path / ".key"

    vault = Vault(key_file=str(key_file), use_keyring=True, keyring_backend=fake)

    assert vault.key_source == "key-file-generated"
    assert key_file.exists()
    token = vault.encrypt(b"fallback")
    second = Vault(key_file=str(key_file), use_keyring=True, keyring_backend=fake)
    assert second.key_source == "key-file"
    assert second.decrypt(token) == b"fallback"


def test_ephemeral_key_when_no_store_or_file():
    vault = Vault(use_keyring=True, keyring_backend=FakeKeyring(fail_get=True, fail_set=True))
    assert vault.key_source == "ephemeral"
    assert vault.decrypt(vault.encrypt(b"ephemeral")) == b"ephemeral"


def test_create_app_uses_keyring_only_for_persistent_databases(tmp_path, monkeypatch):
    import oni.app as appmod

    calls = []
    real_vault = appmod.Vault

    def capture(*args, **kwargs):
        calls.append(kwargs)
        return real_vault(*args, **kwargs)

    monkeypatch.setattr(appmod, "Vault", capture)
    monkeypatch.setenv("ONI_KEYRING_DISABLED", "1")

    appmod.create_app(str(tmp_path / "oni.db"), token="x" * 32, artifacts_dir=str(tmp_path / "art"), run_scheduler=False)
    appmod.create_app(":memory:", token="x" * 32, run_scheduler=False)

    assert calls[0]["key_file"] == str(tmp_path / "art" / ".key")
    assert calls[0]["use_keyring"] is True
    assert calls[1]["key_file"] is None
    assert calls[1]["use_keyring"] is False

"""Secret storage: Windows Credential Manager (via keyring) when available, otherwise an encrypted file. Secrets never go in config files or logs."""
import json, os
from .security import Vault

class SecretStore:
    backend = "abstract"
    def get(self, key): raise NotImplementedError
    def set(self, key, value): raise NotImplementedError
    def delete(self, key): raise NotImplementedError

class MemoryStore(SecretStore):
    backend = "memory"
    def __init__(self): self.d = {}
    def get(self, k): return self.d.get(k)
    def set(self, k, v): self.d[k] = v
    def delete(self, k): self.d.pop(k, None)

class KeyringStore(SecretStore):
    """Windows Credential Manager on Windows (keyring's WinVault backend); Keychain/SecretService elsewhere."""
    def __init__(self, service=None):
        import keyring; self.k, self.service = keyring, service or os.environ.get("ONI_KEYRING_SERVICE", "ONI"); self.backend = "keyring:" + type(keyring.get_keyring()).__name__
    def get(self, key): return self.k.get_password(self.service, key)
    def set(self, key, value): self.k.set_password(self.service, key, value)
    def delete(self, key):
        try: self.k.delete_password(self.service, key)
        except Exception: pass

class VaultFileStore(SecretStore):
    """Fernet-encrypted JSON file; key from ONI_ENCRYPTION_KEY or a 0600 key file next to it."""
    backend = "encrypted-file"
    def __init__(self, path, key_file=None):
        self.path = path; os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True); self.vault = Vault(key_file=key_file or path + ".key")
    def _load(self):
        try: return json.loads(self.vault.decrypt(open(self.path, "rb").read()))
        except FileNotFoundError: return {}
    def _save(self, d):
        tmp = self.path + ".tmp"; open(tmp, "wb").write(self.vault.encrypt(json.dumps(d).encode())); os.replace(tmp, self.path)
    def get(self, k): return self._load().get(k)
    def set(self, k, v): d = self._load(); d[k] = v; self._save(d)
    def delete(self, k): d = self._load(); d.pop(k, None); self._save(d)

def default_store(data_dir):
    """Prefer the OS credential store; fall back to the encrypted file when no usable keyring backend exists (e.g. Docker/Linux server)."""
    want = os.environ.get("ONI_SECRET_BACKEND", "auto")
    if want in ("auto", "keyring"):
        try:
            import keyring
            name = type(keyring.get_keyring()).__name__
            if not any(x in name.lower() for x in ("fail", "null", "chainer")) or want == "keyring":
                s = KeyringStore(); s.get("__probe__"); return s
        except Exception:
            if want == "keyring": raise
    return VaultFileStore(os.path.join(data_dir, "secrets.enc"))

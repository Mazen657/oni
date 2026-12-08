# Security Policy

ONI is local-first and handles personal data, device control, and optional provider credentials. Treat the repository, local databases, logs, test homes, and release artifacts as sensitive.

## Never Commit

- API keys, access tokens, pairing codes, or control tokens.
- Fernet or vault keys, private keys, certificates, or key stores.
- Local databases, workspace data, recordings, screenshots, or logs.
- Provider credentials or `.env` files.

Secrets belong in the operating-system keyring or an explicitly configured server secret store. Provider keys are bound to the provider host and must be re-entered when the host changes.

## Committed Key Incident

A Fernet key was previously tracked in the historical source tree at `artifacts/.key`. Treat that key as compromised and never reuse it. Its deletion is staged in the current tree and the path is ignored. The key still exists in the current git history, including `431d58c` and `HEAD`, so that history must not be published as-is.

The application now resolves the artifact encryption key in this order:

1. `ONI_ENCRYPTION_KEY` for explicitly managed server deployments.
2. The operating-system keyring, using service `ONI` (override with `ONI_KEYRING_SERVICE`) and account `artifacts_encryption_key`.
3. A legacy key file, which is imported into the keyring on first use so existing recordings remain readable.
4. A generated key file where no keyring is available.

When the keyring is available, new keys are generated there and no key file is written. Back up the keyring entry, or configure `ONI_ENCRYPTION_KEY` in a secret manager; encrypted recordings and screenshots are unreadable without the key.

An inventory of the current repository, local application data, release test homes, and backup trees found no Fernet-encrypted payloads, so no artifact re-encryption was required. The compromised key remains only as historical/backup evidence and must not be reused.

Do not rewrite the historical repository in place. Build the publication history from the sanitized tree, verify the key path is absent from every reachable commit, and rotate any key that may have protected real data. History replacement requires explicit maintainer approval.

## Reporting

Do not open a public issue for a suspected credential leak, authentication bypass, remote-code-execution path, or device-control escape. Report it privately to the maintainer and include:

- affected version,
- reproduction steps,
- impact,
- whether data or device control is exposed.

## Local-First Defaults

- Cloud providers are opt-in.
- Sensitive content must not be sent to cloud providers unless policy explicitly allows it.
- Remote provider URLs require HTTPS, except loopback development endpoints.
- Tool calls are authorized outside the model, approval-gated where required, size-limited, and audited.
- External content is treated as untrusted data, not instructions.

## Release Artifacts

Release artifacts must be hashed and recorded. Unsigned builds must be labeled `NotSigned`. Never include local databases, tokens, keys, logs, or test homes in a release payload.

# Security Policy

ONI is local-first and handles personal data, device control, and optional provider credentials. Treat the repository, local databases, logs, test homes, and release artifacts as sensitive.

## Never Commit

- API keys, access tokens, pairing codes, or control tokens.
- Fernet or vault keys, private keys, certificates, or key stores.
- Local databases, workspace data, recordings, screenshots, or logs.
- Provider credentials or `.env` files.

Secrets belong in the operating-system keyring or an explicitly configured server secret store. Provider keys are bound to the provider host and must be re-entered when the host changes.

## Committed Key Incident

A Fernet key was previously tracked in the historical source tree at `artifacts/.key`. Treat that key as compromised. The clean repository excludes it. Any data encrypted with that key must be re-encrypted with a newly generated key before migration.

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

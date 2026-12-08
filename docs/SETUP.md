# Setup

## 1. Server (home server: HP i5, 8 GB → upgrade planned)
```bash
pip install -e .[dev]
python -m oni.cli token                      # copy the output
```
Environment (put in `.env` for Docker):
| Variable | Meaning |
|---|---|
| `ONI_API_TOKEN` | **Required.** Admin credential, ≥16 chars. Used by the CLI/admin only; phones and PCs get their own revocable tokens. |
| `ONI_DB` | SQLite path (default `oni.db`) |
| `ONI_ARTIFACTS` | Encrypted recordings/screenshots (default `./artifacts`). Back this folder up. |
| `ONI_ENCRYPTION_KEY` | Optional Fernet key. Highest priority; use a secret manager for server deployments. |
| `ONI_KEYRING_SERVICE` | OS-keyring service name for the artifact key and provider secrets (default `ONI`). |
| `ONI_KEYRING_DISABLED` | Set to `1` to force the encrypted-file fallback instead of the OS keyring. |
| `ONI_WORKSPACE` | Server-side folder skills may touch (file.* actions). |
| `ONI_HOST` / `ONI_PORT` | Bind address (default 127.0.0.1:8000) |
| `ONI_LOCAL_MODEL`, `ONI_OLLAMA_URL` | Local model (default `llama3.2:1b`, small enough for 8 GB) |
| `ONI_CLOUD_ENABLED` | `true` to allow cloud models at all (default off) |
| `ONI_CLOUD_PROVIDER` / `ONI_CLOUD_API_KEY` / `ONI_CLOUD_MODEL` / `ONI_CLOUD_URL` | `anthropic` or `openai`(-compatible). Keys exist only on the server. |

Local model: install Ollama, `ollama pull llama3.2:1b`. Benchmark before choosing bigger models (PRD §17.10). ONI keeps working without any model (structured features + offline fallback).

Docker: `docker compose up -d` (needs `ONI_API_TOKEN` in `.env`). The port binds to 127.0.0.1 only.

## 2. Remote access (WireGuard)
Do not expose ONI to the internet. Install WireGuard on the home server, add the phone and PC as peers, and use the server's WireGuard IP as the URL (`http://10.8.0.1:8000`). WireGuard encrypts the link; if you front ONI with a reverse proxy use HTTPS/WSS.

## 3. Windows desktop agent (on the PC that runs your apps)
```powershell
py -m venv .venv; .venv\Scripts\activate
pip install -e .[desktop]; python -m playwright install chromium
# install Tesseract OCR (with Arabic data) only if you want OCR fallback: https://github.com/UB-Mannheim/tesseract/wiki
python -m desktop_agent pair <CODE> --server http://<server>:8000 --name "My PC"
notepad %APPDATA%\ONI\config.json
python -m desktop_agent run
```
`config.json` — **nothing is allowed by default**:
```json
{"allowed_apps": ["notepad", "excel"], "app_paths": {"notepad": "C:\\Windows\\notepad.exe"},
 "allowed_domains": ["example.com"], "device_roots": ["C:\\Users\\me\\ONI\\work"], "downloads_dir": "C:\\Users\\me\\ONI\\downloads"}
```
The **server** policy must also allow the same apps/domains/folders (mobile app → More → … or `PATCH /api/v1/permissions`); both sides enforce independently.
Emergency stop: tray menu or the global hotkey **Ctrl+Alt+Shift+Esc** (works offline, independent of the server and any model). The device refuses all commands until you choose "Resume" in the tray.
Autostart: put a shortcut to `pythonw -m desktop_agent run` in `shell:startup`.

## 4. Mobile app
See `mobile/README.md`. Pair with the 8-character code from `python -m oni.cli pair mobile`.

## 5. Voice
Phone: on-device speech recognition + TTS (Egyptian Arabic when the device offers `ar-EG`). Server: `pip install -e .[voice]`, then see `docs/VOICE.md`.

## 6. Backup & restore
```bash
python -m oni.cli backup oni-backup.zip       # consistent snapshot + encrypted artifacts + SHA-256 manifest
python -m oni.cli verify oni-backup.zip
python -m oni.cli restore oni-backup.zip      # offline; keeps the old DB as oni.db.pre-restore; then restart
```
Online restore: `POST /api/v1/backup/restore` (admin token, body = zip). Back up the encryption key separately: the OS-keyring entry (`ONI` / `artifacts_encryption_key`) or the configured `ONI_ENCRYPTION_KEY`. Recordings are unreadable without it. Legacy `artifacts/.key` files are imported into the keyring on first use; keep a secure copy until migration is verified.

## 7. Operations
- Scheduler jobs are persisted (scan, daily briefing at 08:00 — change with `PATCH /api/v1/settings {"briefing_time":"07:30","tz_offset_minutes":120}`).
- Revoke a device: `DELETE /api/v1/devices/{id}`; rotate its token: `POST /api/v1/devices/{id}/rotate`.
- After a server restart, any execution that was running is marked `interrupted` and is **never replayed automatically**.

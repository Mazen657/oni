# RUN_ONI.md - Windows deployment guide

## 1. Prerequisites (Windows 10/11)
- Python 3.10+ (`py --version`)
- Optional: Ollama (`ollama pull llama3.2:1b`)
- Optional: Tesseract OCR (Arabic) for desktop OCR fallback
- Optional: WireGuard for remote access

## 2. Install ONI
```powershell
cd D:\hard\Work\Project\ONI\oni
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -e ".[desktop,dev]"
python -m playwright install chromium
```

## 3. Admin token (automatic in local dev)
`start_server.ps1` generates and persists a local token in `.oni_local_token` if `ONI_API_TOKEN` is not set. For production, set `ONI_API_TOKEN` explicitly.

## 4. Configure environment
Create `.env` in project root:
```powershell
@"
ONI_API_TOKEN=<token-from-step-3>
ONI_DB=oni.db
ONI_ARTIFACTS=./artifacts
ONI_WORKSPACE=./workspace
ONI_HOST=127.0.0.1
ONI_PORT=8000
ONI_LOCAL_MODEL=llama3.2:1b
ONI_OLLAMA_URL=http://127.0.0.1:11434
ONI_CLOUD_ENABLED=false
"@ | Set-Content .env
```

## 5. Initialize database
Database is created automatically on first server start in `oni.db`.

## 6. Start server
```powershell
.\scripts\start_server.ps1
```
Or manually:
```powershell
$env:ONI_API_TOKEN="<token>"
python -m oni.app
```
Health check:
```powershell
Invoke-RestMethod http://127.0.0.1:8000/api/v1/agent/status -Headers @{Authorization="Bearer $env:ONI_API_TOKEN"}
```

## 7. Pair desktop agent
```powershell
$code = (Invoke-RestMethod -Method Post http://127.0.0.1:8000/api/v1/devices/pairing -Headers @{Authorization="Bearer $env:ONI_API_TOKEN"} -Body (@{kind="desktop"} | ConvertTo-Json) -ContentType "application/json").code
python -m desktop_agent pair $code --server http://127.0.0.1:8000 --name "My PC"
```
Edit `%APPDATA%\ONI\config.json` with allowed apps/domains/folders.

## 8. Start desktop agent
```powershell
.\scripts\run_desktop_agent.ps1
```
Or manually:
```powershell
python -m desktop_agent run
```

## 9. Pair mobile
```powershell
$code = (Invoke-RestMethod -Method Post http://127.0.0.1:8000/api/v1/devices/pairing -Headers @{Authorization="Bearer $env:ONI_API_TOKEN"} -Body (@{kind="mobile"} | ConvertTo-Json) -ContentType "application/json").code
Write-Output $code
```
Enter code in mobile app.

## 10. Shutdown
```powershell
# Stop agent: Ctrl+C in its console or tray -> Exit
# Stop server: Ctrl+C
```

## 11. Backup
```powershell
python -m oni.cli backup oni-backup.zip
python -m oni.cli verify oni-backup.zip
```

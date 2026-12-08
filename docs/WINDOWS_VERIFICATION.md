# Windows manual verification checklist (things automation can't see)
Run `pytest tests/windows -v` first (automated Notepad/UIA checks). Then by hand, with `python -m desktop_agent run`:
1. Tray icon appears; tooltip shows status, allowed app/domain/folder counts, passive/recording state.
2. Kill the server → icon goes grey; restart server → reconnects within 30 s.
3. Tray → *Start Teach Mode*: a red "ONI is recording" badge appears and stays on top; icon turns red.
4. In Notepad click and type text; type into a password box; stop. In the app → More → Monitoring: session has events; password value absent; `GET /monitoring/sessions/{id}` shows no keystroke events.
5. Analyze the session (`POST /workflows/analyze`), resolve questions, create the skill, test it, publish, run it from the phone.
6. Press **Ctrl+Alt+Shift+Esc** during a run: execution stops, icon red, server shows paused, new commands are refused until tray → *Resume*.
7. Enable passive observation on the phone; switch between apps for a minute; `GET /monitoring/status` shows app/time metadata only; add an app to `excluded_apps` — it disappears from stored data.
8. Revoke the device (`DELETE /devices/{id}`): the agent stops retrying and shows "unauthorized".

## Clean-machine installer test plan (deferred)

Candidate artifacts for the deferred Phase 9 run:

- `dist\ONI-Flutter-Setup-2.0.0.exe` - 108,511,464 bytes, SHA-256 `74244C2D5C1544D799AC9EECBE4BA69DE71ADBF98B55F534FBCBF71A5026F2AF`
- `dist\ONI-Flutter\ONI.exe` - 200,192 bytes, version `2.0.0+1`, SHA-256 `A50B0433C2A29B5B9BEEFA2482943A8EC405EEFBEC3C0B97E1713756AE343286`
- `dist\ONI-Flutter\backend\ONI-backend.exe` - 15,281,382 bytes, SHA-256 `570C7A5B7A620F66B347348A6F2AB19B5B356F42E9D8CE1294FBB5D24F8C9A1E`

Recompute hashes after any rebuild.

Environment: fresh Windows 10/11 x64 VM snapshot, standard non-admin user, no ONI or Python installed, network available for Edge/provider checks. Use a throwaway Windows user because Flutter secure storage writes to `%APPDATA%\ONI\ONI`, not `%LOCALAPPDATA%`.

1. Verify the artifact hashes. Confirm the installer runs as a standard user without a UAC/admin prompt; expect an unsigned-app SmartScreen warning.
2. Install with defaults. Confirm `%LOCALAPPDATA%\Programs\ONI\ONI.exe`, `backend\ONI-backend.exe`, Start Menu/desktop shortcuts, the uninstall entry, and no Python dependency.
3. First launch: window opens, backend starts, `/healthz` is reachable, `%LOCALAPPDATA%\ONI` contains the database, and `schema_info` reports `3` with 30 tables including `mcp_servers`. Confirm tokens are absent from logs.
4. Close and reopen the app. Confirm one backend sidecar, no duplicate sidecars, and no orphan `ONI-backend.exe` after exit or on the next launch.
5. Port conflict: occupy candidate ports and confirm a clean failure or fallback instead of a hang.
6. Manual fallback: temporarily rename `ONI-backend.exe`; confirm the app still opens and offers manual pairing.
7. Upgrade from the protected legacy `ONI-Setup-2.0.0.exe`: install legacy, create data, then run the Flutter installer over it. Confirm same-AppId upgrade, one uninstall entry, and preserved database/settings.
8. Uninstall and keep data: program files and shortcuts are removed; `%LOCALAPPDATA%\ONI` and `%APPDATA%\ONI` remain.
9. Reinstall: existing database/settings are reused without a new first-run reset.
10. Uninstall and remove data: `%LOCALAPPDATA%\ONI` is removed; also verify the Flutter secure-storage files under `%APPDATA%\ONI\ONI` and any related Credential Manager entries are removed. Known gap: the current candidate deletes only `%LOCALAPPDATA%\ONI`, so credential cleanup is expected to fail until packaging is fixed.
11. Confirm no `ONI.exe`/`ONI-backend.exe` processes remain, no autostart Run key exists unless explicitly enabled, and installer/uninstall logs contain no secrets.
12. Record pass/fail, screenshots, OS build, installer hash, and any deviations in the Phase 10 release evidence.

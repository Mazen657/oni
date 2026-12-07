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

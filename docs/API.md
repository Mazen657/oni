# API (`/api/v1`, Bearer token; interactive docs at `/docs`)
Credentials: **admin** token (env) · **mobile** device token (full user API) · **desktop** device token (only `/ws/device`, `/devices/me`). Every response carries `x-correlation-id`; mutating requests with `X-Request-Id` are de-duplicated; errors are `{"error":{"code","message"}}`; rate-limited (429).

| Area | Endpoints |
|---|---|
| Agent | `POST /agent/chat` `/plan` `/execute` `/cancel` `/stop-all` `/pause` `/resume` · `GET /agent/status` `/activity` · `POST /agent/tasks/{id}/breakdown` · `GET /executions[/{id}]` |
| Projects/Tasks | `GET/POST /projects` · `GET/PATCH /projects/{id}` · `GET/POST /tasks` · `GET/PATCH /tasks/{id}` · `POST /tasks/{id}/complete|defer|dependencies` |
| Planning | `GET /planning/recommendation` `/planning/current` · `POST /planning/daily` `/recalculate` `/feedback` · `GET /intelligence/estimate/{id}` `/intelligence/summary` |
| Memory | `GET/POST /memory` · `PATCH/DELETE /memory/{id}` · `POST /memory/{id}/confirm` |
| Skills | `GET/POST /skills` · `GET/PATCH /skills/{id}` · `POST /skills/{id}/advance/{state}` `/approve` `/test` `/execute` `/disable` `/rollback/{v}` `/schedule` · `GET /skills/{id}/executions` |
| Permissions | `GET/PATCH /permissions` · `GET /approvals` · `POST /approvals/{id}/approve|reject` |
| Monitoring | `GET /monitoring/status` `/patterns` `/sessions[/{id}]` · `PATCH /monitoring/config` · `POST /monitoring/passive/start|stop` `/teach/start|stop` · `DELETE /monitoring/sessions/{id}` |
| Workflows | `POST /workflows/analyze` · `GET /workflows[/{id}]` · `POST /workflows/{id}/resolve` `/skill` |
| Devices (admin) | `POST /devices/pairing` · `POST /devices/register` (public, one-time code) · `GET /devices` · `DELETE /devices/{id}` · `POST /devices/{id}/rotate` |
| Misc | `GET /notifications` · `POST /notifications/{id}/ack` · `PATCH /settings` · `POST /voice/chat` `/voice/confirm` · `POST /backup` `/backup/restore` (admin) |

## WebSockets (Bearer header)
- `/ws/agent` (admin/mobile): send `{"type":"chat","message","conversation_id","request_id"}` → `chunk`* then `done`; also pushes `notification`, `event`, `execution`, `step`. `{"type":"stop_all"}` is the emergency stop.
- `/ws/executions`: execution/step progress only.
- `/ws/device` (desktop): server→device `command{id,action,params,expires_at,timeout}`, `stop_all`, `recording{op:start|stop}`, `monitoring{...}`, `heartbeat_ack`; device→server `result`, `heartbeat`, `observation`, `recording_event|screenshot|stopped`, `emergency_stop`, `teach_request`. Commands past `expires_at` are refused by the device (no replay after reconnect).

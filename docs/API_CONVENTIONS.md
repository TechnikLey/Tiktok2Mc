# API conventions

This document describes the conventions the REST API already follows. It is a
description, not a new contract: existing endpoints and response shapes are
kept stable so the dashboard, bridge and plugins that talk to `/api/v1` do not
break. New endpoints should follow these rules.

## Base path and transport

- All HTTP endpoints live under `/api/v1` (mounted by `src/core/api/routes/__init__.py`).
- Payloads are JSON (`application/json`). File uploads use `multipart/form-data`.
- Real-time data uses SSE (`GET /api/v1/events/stream`, `/logs/stream`,
  `/overlay/stream`, `/plugins/{name}/stream`; authenticated with `?key=`)
  and WebSocket (`GET /api/v1/ws`); they are not part of the JSON
  request/response conventions below.

## Authentication

- When an API key is configured, requests carry it in the `X-API-Key` header.
- Missing/invalid keys produce `401` with the standard error body.
- Bridge-originated event calls additionally use the bridge token headers
  (`X-T2M-Source`, `X-T2M-Bridge-Token`); these are only used for ingress trust,
  not for general API authentication.

## Success responses

Two equivalent styles are in use and both are intentional:

1. **Pydantic response models** for stable, documented read APIs
   (`response_model=...`), e.g. health, plugin listings, server listings.
2. **Plain JSON objects** for action-style endpoints
   (e.g. `{"status": "ok"}`), where the shape is simple and adding fields is
   expected. `status` is `"ok"` on success unless the endpoint documents a
   different state machine (for example backup verification returns
   `ok`/`mismatch`/`unverified`).

List responses wrap their array in a named key (`{"plugins": [...]}`,
`{"instances": [...]}`) instead of returning a bare JSON array, so additional
metadata can be added without breaking clients.

## Errors

- Errors are raised as `fastapi.HTTPException` and use FastAPI's envelope:

  ```json
  {"detail": "Human-readable message"}
  ```

  Validation errors from Pydantic use `422` with `detail` as a list of field
  errors.
- Status codes are used consistently:
  - `400` invalid input or an operation that is not allowed for this resource
  - `401` missing/invalid API key
  - `404` unknown resource (plugin, instance, backup, version)
  - `409` conflicts such as duplicate plugin/instance names or ports
  - `500` unexpected server-side failure; `502` upstream failure (e.g. PaperMC)
- Messages are user-facing English sentences; logs carry the technical detail.

## Naming and parameters

- Path segments are lowercase; multi-word segments use hyphens
  (`/plugins/{name}/...`, `/servers/instances/{instance_id}`).
- Query parameters are snake_case (`?limit=`, `?category=`).
- Request bodies are snake_case JSON (Pydantic models in `api/models.py` or the
  route module).
- Backups, logs and diagnostics are read-only listings plus explicit action
  endpoints (`POST .../restore`, `DELETE .../trace`); nothing is mutated by a
  `GET`.

## Thin routes

Routes validate the HTTP contract and translate to/from services; business
logic belongs in `src/core/api/services/`. The server routes are the reference
implementation: see `core/api/services/server_files.py`.

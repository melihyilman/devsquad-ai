# REST & Replayable SSE API Reference

Interactive OpenAPI 3.1 documentation is automatically served at `GET /docs` and `GET /redoc`.

## Authentication & Ownership

- Pass `X-API-Key: <DEVSQUAD_API_KEY>` or `Authorization: Bearer <DEVSQUAD_API_KEY>` when `REQUIRE_AUTH=true`.
- Pass optional `X-Operator-Id` header (defaults to `local-operator`); projects and runs are scoped per operator identity.

## Endpoints Summary

| Method & Path | Status | Description |
|---|---|---|
| `GET /api/health` | `200` | Platform readiness and active provider mode |
| `POST /api/projects` | `201` | Register GitHub URL or allowed local repository |
| `GET /api/projects` | `200` | List owned projects |
| `GET /api/projects/{id}` | `200` | Fetch project details |
| `POST /api/projects/{id}/index` | `202` | Enqueue async Qdrant Code RAG indexing job |
| `GET /api/projects/{id}/index` | `200` | Inspect latest index revision, chunk count, and status |
| `POST /api/projects/{id}/runs` | `202` | Launch stateful multi-agent workflow run |
| `GET /api/runs` | `200` | List runs (optional `?project_id=` filter) |
| `GET /api/runs/{id}` | `200` | Full run state, tasks, design, citations, QA/review reports, budgets, approvals |
| `GET /api/runs/{id}/events` | `200` | Replayable SSE stream (`Last-Event-ID` or `?after_seq=N&follow=true`) |
| `GET /api/runs/{id}/diff` | `200` | Live unified diff and canonical `diff_sha256` |
| `GET /api/runs/{id}/artifacts` | `200` | List build, test, lint, diff, and PR draft artifacts |
| `GET /api/runs/{id}/artifacts/{artifact_id}` | `200` | Read scrubbed artifact text content |
| `POST /api/runs/{id}/input` | `200` | Answer Product Owner clarification questions and resume graph |
| `POST /api/runs/{id}/approvals/{approval_id}` | `200` | Submit `approve`, `request_changes`, or `reject` decision |
| `POST /api/runs/{id}/cancel` | `200` | Cooperatively cancel an active workflow run |
| `POST /api/runs/{id}/resume` | `200` | Resume an interrupted/failed run from its latest checkpoint |

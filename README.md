# DevSquad AI

A stateful, multi-agent software engineering platform that turns feature requests into validated code changes and human-approved GitHub pull requests.

## What DevSquad AI Does

- **Analyze requirements and existing repository context** using structured Product Owner & Software Architect contracts.
- **Coordinate specialized engineering agents with LangGraph** (`StateGraph`, conditional routing, bounded repair cycles, durable checkpoints, and native `interrupt()` / `Command(resume=...)` human-in-the-loop pauses).
- **Retrieve relevant source code using agentic RAG and Qdrant** with Python AST + TypeScript/JavaScript Tree-sitter chunking, hybrid dense + sparse BM25 Reciprocal Rank Fusion (RRF), working-tree dirty-file overlay, and reranking.
- **Apply real code changes and execute builds/tests in isolated workspaces** backed by per-run Git worktrees and hardened container/subprocess sandboxes.
- **Repair failures within configured limits and review the resulting diff** via independent QA Engineer and Code Reviewer agents before release preparation.
- **Publish a pull request only after explicit human approval** cryptographically bound to the exact repository, branch, commit SHA, and unified diff SHA-256 hash.

## Demo

Included reproducible target repository: `examples/demo-ecommerce` (Python/FastAPI + SQLAlchemy + React/TypeScript checkout app).

Example feature request:

```text
Implement percentage-based discount coupons during checkout.
Validate coupon expiration dates, usage limits and minimum order values.
Persist coupon usage, expose the necessary API endpoints, update the React
checkout UI, and add automated tests. Follow the existing architecture.
```

Run the full end-to-end automated verification of this scenario (including unseen acceptance assertions):

```bash
cd backend
uv run pytest tests/e2e/test_demo_ecommerce_coupons.py -v
```

## Architecture

### System Architecture

```mermaid
flowchart LR
    UI["React / TypeScript Dashboard"] --> API["FastAPI REST + Replayable SSE"]
    API --> DB[("PostgreSQL 16 / SQLite Local")]
    API --> BUS["Redis 7 / ARQ Worker"]
    BUS --> LG["LangGraph Stateful Runtime"]
    LG --> DB
    LG --> AG["8 Role-Scoped Agents"]
    AG --> LC["LangChain LLM Factory"]
    AG --> TG["Typed Tool Gateway"]
    TG --> POL["RBAC & Diff-Hash Policy Engine"]
    POL --> RAG["Code Retrieval Service + Overlay"]
    RAG --> QD[("Qdrant VectorDB: Dense + Sparse BM25")]
    POL --> SB["Isolated Git Worktree + Sandbox Runner"]
    POL --> GH["GitHub REST & Git Push Adapter"]
```

### LangGraph Workflow Topology

```mermaid
flowchart TD
    A["Feature Request / GitHub Issue"] --> B["Prepare Isolated Git Worktree"]
    B --> C["Index Code into Qdrant & Run Baseline Checks"]
    C --> D["Product Owner"]
    D --> E{"Blocking Ambiguity?"}
    E -->|Yes| F["Interrupt: Awaiting User Clarification"]
    F --> D
    E -->|No| G["Software Architect (Agentic Code RAG)"]
    G --> H["Supervisor: Dependency & Budget Router"]
    H --> I["Backend Developer"]
    H --> J["Frontend Developer (Skipped when unneeded)"]
    I --> H
    J --> H
    H --> K["QA Engineer (Sandbox Build & Tests)"]
    K --> L{"Ground-Truth Tests Pass?"}
    L -->|No| M["Analyze Failures & Check Retry Budget"]
    L -->|Yes| N["Code Reviewer"]
    N --> O{"Review Verdict?"}
    O -->|Changes Requested| M
    M -->|Within Limits| H
    M -->|Budget Exhausted| U["Failed / Blocked with Evidence"]
    O -->|Approved| P["DevOps: Branch, Commit & PR Draft"]
    P --> Q["Interrupt: Human Approval Gate"]
    Q -->|Approve Matching Diff Hash| R["Push Branch & Create GitHub PR"]
    Q -->|Request Changes| M
    Q -->|Reject| S["Cancelled (Local Patch Retained)"]
    R --> T["Completed with PR URL & Artifacts"]
```

## Agent Roles

| Agent | Responsibility | Validated Schema Contract | Scoped Tool Access |
|---|---|---|---|
| **Supervisor** | Dependency scheduling, skip logic, budget & retry routing | `SupervisorDecision` | Read-only state/diff/artifacts |
| **Product Owner** | Scope analysis, acceptance criteria, subtasks, ambiguity detection | `RequirementsSpec`, `TaskSpec[]` | Repo read, search, `read_issue` |
| **Software Architect** | Multi-hop Agentic Code RAG, citations, API & data design | `TechnicalDesign` | `search_code`, `find_symbol`, `read_file`, `inspect_dependencies` |
| **Backend Developer** | Python/API/service/persistence changes (read-before-write enforced) | `ImplementationReport` | Scoped search, `read_file`, `apply_patch`, `write_file`, sandbox checks |
| **Frontend Developer** | React/TypeScript UI & state integration (no-op if not needed) | `ImplementationReport` | Scoped search, `read_file`, `apply_patch`, `write_file`, sandbox checks |
| **QA Engineer** | Independent test authoring (test paths only) & sandbox verification | `TestReport` | Test file writes (assertion removal blocked), `run_tests`, `run_build` |
| **Code Reviewer** | Functional, architectural, and security diff review (never edits code) | `ReviewReport` | Read-only `get_git_diff`, `read_file`, `search_code`, `read_artifact` |
| **DevOps / Release** | Local branch/commit, PR draft, HITL gate, idempotent push & PR | `PullRequestDraft` | Local Git write + approval-gated `push_branch` & `create_pull_request` |

## AI Stack and Why Each Technology Is Used

- **LangGraph:** Stateful graph execution, conditional repair cycles, durable PostgreSQL/SQLite checkpointing, and native `interrupt()` / `Command(resume=...)` pauses.
- **LangChain:** Provider-independent chat model bindings (`Gemini`, `OpenAI`, `Anthropic`, `Ollama`, `OpenAI-compatible`), `StructuredTool` bindings, `BaseRetriever`, usage callbacks, and `.with_structured_output()` Pydantic validation.
- **Qdrant VectorDB:** Stores AST/Tree-sitter code chunks with named `dense` and `sparse` (IDF/BM25) vectors, executing server-side `project_id + repository_id + revision_id` filtered Reciprocal Rank Fusion (`Fusion.RRF`).
- **AST & Tree-sitter Parsing:** Extracts Python classes/methods/functions and TypeScript/TSX/JS exports with accurate line ranges instead of blind character slicing.
- **Working-Tree Overlay & Reranking:** Ensures mid-run modified or newly created files immediately shadow base-commit Qdrant chunks, followed by cross-encoder / code-symbol reranking.

## Prerequisites

- **Python:** `3.11+` (`<3.13`) and [`uv`](https://docs.astral.sh/uv/) (`0.5+`)
- **Node.js:** `22+` and `pnpm` (`10+`)
- **Docker & Docker Compose:** `24+` (recommended for full PostgreSQL 16 + Qdrant + Redis 7 + containerized sandbox deployment; standalone local SQLite + embedded Qdrant mode also works without Docker).

## Configuration and Model Providers

Copy `.env.example` to `.env`:

```bash
cp .env.example .env
```

Key environment variables (never commit real secrets):
- `LLM_PROVIDER` (`gemini` | `openai` | `anthropic` | `openai_compatible` | `ollama` | `fake_scripted`), `LLM_MODEL`, `LLM_API_KEY` (Secret)
- `EMBEDDING_PROVIDER` (`fastembed` local \$0 default | `openai` | `gemini` | `ollama` | `deterministic_hash`), `EMBEDDING_MODEL`
- `DATABASE_URL`, `CHECKPOINT_DATABASE_URL`, `QDRANT_URL`, `REDIS_URL`
- `GITHUB_TOKEN` (Secret — fine-grained PAT scoped only to allowed target repositories), `GITHUB_ALLOWED_REPOS`
- `SANDBOX_MODE` (`docker` | `local_restricted`), `SANDBOX_NETWORK_POLICY=none`
- Budget caps: `MAX_AGENT_ITERATIONS`, `MAX_TOOL_CALLS`, `MAX_REPAIR_ATTEMPTS`, `MAX_RUN_SECONDS`, `MAX_RUN_TOKENS`, `MAX_RUN_COST_USD`

> **External Data & Cost Notice:** When configured with a cloud `LLM_PROVIDER` or cloud `EMBEDDING_PROVIDER`, relevant source code snippets from indexed repositories are transmitted to that provider and incur token usage charges bounded by `MAX_RUN_TOKENS` / `MAX_RUN_COST_USD`. Use `LLM_PROVIDER=ollama` + `EMBEDDING_PROVIDER=fastembed` for 100% local execution.

## Quick Start

### Option A: Full Docker Compose Stack (PostgreSQL + Qdrant + Redis + Worker + UI)

```bash
cp .env.example .env
# Optional: build isolated sandbox runner images
docker compose --profile sandbox-images build
# Start full stack
docker compose up --build -d
# Run database migrations
docker compose exec backend uv run alembic upgrade head
# Verify API health
curl http://localhost:8000/api/health
```

- **Mission Control Dashboard:** `http://localhost:5173`
- **FastAPI OpenAPI / Swagger UI:** `http://localhost:8000/docs`

To stop services and clean volumes:
```bash
docker compose down -v
```

### Option B: Turnkey Local Developer Setup (No Docker Required)

Start the entire local stack (Ollama daemon if installed, Alembic SQLite migration, FastAPI backend on `127.0.0.1:8000`, and React Mission Control Dashboard on `127.0.0.1:5173`) with a single script:

```bash
./scripts/start_local.sh
```

Stop local background processes anytime:

```bash
./scripts/stop_local.sh
```

Or run the two processes manually in separate terminals:

```bash
# Terminal 1 — Backend API (loads root ../.env automatically)
cd backend
uv sync
uv run alembic upgrade head
NO_PROXY=localhost,127.0.0.1,::1 uv run uvicorn app.main:app --host 127.0.0.1 --port 8000

# Terminal 2 — React Mission Control Dashboard
cd frontend
pnpm install
pnpm run dev
```

## Running the Demo Repository

1. Open `http://localhost:5173`.
2. Add project **`demo-ecommerce`** pointing to `/examples/demo-ecommerce` (Docker) or `<repo_root>/examples/demo-ecommerce` (Local).
3. Click **Index / Reindex** to parse Python & React TSX symbols into Qdrant.
4. Paste the Section 3 Checkout Discount Coupon prompt and click **Launch DevSquad Workflow**.
5. Inspect live SSE events, grounded Code RAG citations, unified diff, and QA test logs, then click **Approve Exact Diff & Proceed**.

## Dashboard and API Documentation

Interactive OpenAPI 3.1 docs are served at `/docs` and `/redoc`. Full endpoint contracts and SSE `Last-Event-ID` replay semantics are documented in `docs/api.md`.

## Testing and Evaluation

```bash
# 1. Backend lint, static typing, unit, security, integration & E2E tests
cd backend
uv run ruff check app tests
uv run mypy app
uv run pytest tests/ -v --cov=app

# 2. Frontend TypeScript check, Vitest component suite & production bundle
cd ../frontend
pnpm run typecheck
pnpm test
pnpm run build

# 3. Retrieval ablation (Dense vs Hybrid+RRF+Rerank) & Multi-Agent Safety Evaluation
cd ..
PYTHONPATH=backend uv run --project backend python -m evals.runner --suite all --compare-dense-vs-hybrid
```

Latest measured evaluation artifacts are written to `evals/reports/latest_eval_report.md` and `evals/reports/latest_eval_report.json`.

## Security and Trust Boundaries

- **Canonical Workspace Confinement:** All file operations resolve canonical paths inside per-run Git worktrees; parent traversal (`..`), external symlinks, and direct `.git/` writes are rejected.
- **Externalized RBAC & Read-Before-Write:** Enforced in `ExecutionPolicyEngine` outside the LLM. Code Reviewer cannot write files; QA Engineer can only write test files and cannot strip assertions or add test skips.
- **Hardened Execution Profiles:** Arbitrary shell strings are never executed. Only allowlisted `ExecutionProfile` argv templates run inside non-root (`10001:10001`), `--read-only`, `--cap-drop ALL`, `--network none` containers (or scrubbed secret-free subprocesses in `local_restricted` mode).
- **Cryptographic HITL Approval:** Remote `push_branch` and `create_pull_request` are blocked server-side unless an `ApprovalRequest` is `approved` and its `diff_sha256` and `head_commit_sha` match the live worktree. Any post-approval edit automatically invalidates the approval.
- **Container Threat Model Caveat:** Standard Docker containers share the host Linux kernel; untrusted hostile multi-tenant workloads require microVM/sandboxed runtimes (`gVisor` / `Firecracker`). See `docs/security.md`.

## Limitations

- Built-in structure-aware AST/Tree-sitter chunkers target **Python**, **TypeScript/TSX**, **JavaScript**, and **Markdown** (other text files use line-window fallback).
- Auto-merge, force-push, branch deletion, destructive production DB migrations, and automated production deployments are intentionally out of scope by design.

## Repository Structure

```text
my-dev-squad/
├── backend/
│   ├── alembic/             # Async SQLAlchemy database migrations
│   ├── app/
│   │   ├── agents/          # RoleAgentExecutor + 8 specialized agent implementations
│   │   ├── api/             # FastAPI routes, OpenAPI schemas, auth dependencies
│   │   ├── domain/          # Pydantic V2 contracts, enums, typed error hierarchy
│   │   ├── execution/       # Git worktree manager, sandbox runner, RBAC policy, artifacts
│   │   ├── integrations/    # LangChain LLM factory, GitHub REST/Git adapter
│   │   ├── observability/   # structlog setup & deterministic secret redaction
│   │   ├── orchestration/   # LangGraph StateGraph, checkpointer, HITL interrupts
│   │   ├── persistence/     # SQLAlchemy 2.0 ORM models & async repositories
│   │   ├── retrieval/       # Exclusion policy, AST/Tree-sitter chunking, Qdrant RRF, overlay
│   │   ├── tools/           # ToolGateway, all 21 typed tools, optional MCP bridge
│   │   └── workers/         # Redis/in-memory event bus & ARQ worker tasks
│   └── tests/               # Unit, security, integration, and Section 3 E2E suites
├── frontend/                # React 19 + TypeScript + Tailwind Mission Control UI
├── sandbox/                 # Hardened non-root Python & Node sandbox Dockerfiles
├── evals/                   # Retrieval ablation & workflow evaluation runner + reports
├── examples/demo-ecommerce/ # Target FastAPI + React checkout fixture repository
├── docs/                    # Architecture, security, API, evaluation docs, and ADRs
├── docker-compose.yml
├── .env.example
├── AGENTS.md
└── LICENSE
```

## Contributing

1. Read `AGENTS.md` and `docs/adr/` before modifying code.
2. Add unit/integration tests for every tool, policy rule, or graph transition change.
3. Ensure `ruff`, `mypy`, `pytest`, `pnpm run typecheck`, and `pnpm test` pass before opening a PR.

## License

Released under the [MIT License](LICENSE).

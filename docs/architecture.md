# DevSquad AI — System Architecture

## Layered Separation of Concerns

DevSquad AI strictly separates orchestration, domain contracts, retrieval, execution policies, persistence, and HTTP transport:

1. **API & Streaming Layer (`backend/app/api/`, `backend/app/workers/bus.py`)**
   - Stateless FastAPI endpoints enqueue long-running indexing and workflow tasks onto ARQ/Redis (or managed async tasks in standalone local mode).
   - Every state transition and tool call appends a monotonically numbered `RunEventModel` (`sequence_id`) in PostgreSQL/SQLite and fans out over Pub/Sub for gapless SSE replay (`Last-Event-ID`).

2. **Orchestration Layer (`backend/app/orchestration/`)**
   - `DevSquadOrchestrator` compiles a `StateGraph(WorkflowState)` backed by `AsyncPostgresSaver` / `AsyncSqliteSaver`.
   - Deterministic transitions (task dependency topological order, skip-frontend checks, budget ceilings, retry counters, and diff-hash comparison) are written in pure Python rather than delegated to free-form LLM text.
   - Human-in-the-loop pauses use native LangGraph `interrupt()` and resume via `Command(resume=...)`.

3. **Specialized Agents Layer (`backend/app/agents/`)**
   - Each of the 8 roles (`Supervisor`, `Product Owner`, `Software Architect`, `Backend Developer`, `Frontend Developer`, `QA Engineer`, `Code Reviewer`, `DevOps`) runs through `RoleAgentExecutor`, receiving only its RBAC-permitted `StructuredTool` subset and finalizing into a Pydantic V2 contract via `.with_structured_output()`.
   - Ground-truth post-checks verify that `QA Engineer` cannot report `passed=True` without a real `exit_code == 0` test artifact in `ArtifactModel`.

4. **Code RAG Layer (`backend/app/retrieval/`)**
   - `CodeChunker` uses Python `ast` and `tree-sitter` (`python`, `typescript`, `tsx`, `javascript`) to index complete symbols with import/class headers and exact line numbers.
   - `QdrantHybridStore` stores named `dense` and `sparse` (IDF/BM25 identifier) vectors, executing `Prefetch` + `Fusion.RRF` strictly filtered by `project_id`, `repository_id`, and `revision_id`.
   - `CodeRetrievalService` overlays uncommitted/dirty worktree files at query time so agents never read stale pre-patch chunks.

5. **Execution & Trust Boundary Layer (`backend/app/execution/`, `backend/app/tools/`)**
   - Every run operates inside an isolated `git worktree` pinned to `base_commit_sha`.
   - `ToolGateway` wraps all 21 tools with RBAC checks, read-before-write verification, secret scrubbing, byte caps, and `<untrusted_tool_output>` prompt-injection delimiters.

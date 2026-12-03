# ADR 0001: LangGraph Stateful Orchestration & Native Interrupts

- **Status:** Accepted
- **Context:** Multi-agent software engineering workflows require cyclic test-repair loops, durable crash recovery, strict budget ceilings, and human-in-the-loop pauses before external Git/GitHub mutations.
- **Decision:** Use `LangGraph` `StateGraph(WorkflowState)` compiled with `AsyncPostgresSaver` (and `AsyncSqliteSaver` for zero-daemon local/test execution). Keep deterministic transitions (dependency scheduling, budget limits, retry counters, diff-hash verification) in pure Python conditional edges, and pause execution via native `interrupt()` / `Command(resume=...)`.
- **Consequences:** Workflows survive worker restarts, never spin in unbounded LLM loops, and enforce human approval outside model control.

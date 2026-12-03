# Security Model & Trust Boundaries

## Threat Model Principles

DevSquad AI treats **both target repository contents and LLM-generated code/arguments as untrusted**. Security rules are enforced in deterministic Python code (`ExecutionPolicyEngine`, `WorkspaceManager`, `SandboxRunner`, `ToolGateway`)—never solely via system prompts.

## Enforced Controls

1. **Workspace Path Confinement (`resolve_safe_workspace_path`)**
   - Rejects absolute paths, `~` expansion, `..` traversal, symlinks pointing outside the worktree, symlink leaf writes, and any direct access to `.git/`.
   - Local project onboarding validates paths against `ALLOWED_LOCAL_ROOTS`.

2. **Role-Based Tool Matrix & Read-Before-Write**
   - `Code Reviewer` has zero write or git-mutation tools.
   - `QA Engineer` is restricted strictly to test file paths (`tests/**`, `test_*.py`, `*.test.tsx`) and is blocked from deleting test files, reducing `assert` counts, or injecting `pytest.mark.skip`.
   - `apply_patch` and overwriting `write_file` require the invoking role to have read the target file at its current SHA-256 content hash via `read_file`.

3. **Allowlisted Sandbox Execution Profiles**
   - Models never pass shell command strings. Tools (`run_build`, `run_tests`, `run_lint`) accept an allowlisted `profile_name` mapped to a fixed `argv` tuple (`shell=False`).
   - Extra arguments are validated against shell metacharacters, path traversal, and disallowed flags.
   - In `SANDBOX_MODE=docker`, containers run as non-root `10001:10001`, `--read-only`, `--cap-drop ALL`, `--security-opt no-new-privileges:true`, `--pids-limit 128`, `--network none`, with `/tmp` mounted `noexec,nosuid` and zero host credentials, SSH sockets, or Docker sockets mounted.

4. **Cryptographic Human-in-the-Loop (HITL) Gate**
   - `push_branch` and `create_pull_request` verify in the database that an `ApprovalRequest` is `approved` AND that both `head_commit_sha` and `diff_sha256` match the live worktree.
   - Any workspace edit after approval automatically transitions the approval to `invalidated`.
   - Protected branches (`main`, `master`, `production`), force-push, and auto-merge are blocked.

5. **Secret Scrubbing & Prompt-Injection Defense**
   - `SecretRedactor` scrubs configured secrets, GitHub PATs, API keys, Bearer headers, and PEM keys across structured logs, SSE events, DB payloads, and artifacts.
   - All tool outputs returned to models are wrapped in `<untrusted_tool_output>` tags, and ingestion excludes `.env*` (except `.env.example`), `*.pem`, `*.key`, and `*credentials*`.

## Container Isolation Disclaimer

Standard Docker containers share the host kernel and are designed for single-operator workstations or trusted CI runners. Deploying DevSquad AI as a public multi-tenant SaaS executing untrusted third-party repositories requires stronger virtualization boundaries such as **gVisor (`runsc`)**, **Kata Containers**, or **Firecracker microVMs**.

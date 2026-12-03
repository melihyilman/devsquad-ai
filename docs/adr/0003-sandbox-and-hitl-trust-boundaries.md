# ADR 0003: Hardened Sandbox Profiles & Cryptographic Diff-Hash Approval

- **Status:** Accepted
- **Context:** Giving LLM agents arbitrary shell access or unrestricted GitHub push credentials creates severe command-injection, credential-exfiltration, and unauthorized code-publishing risks.
- **Decision:** Forbid shell string execution; expose only allowlisted `ExecutionProfile` argv templates inside hardened non-root (`10001:10001`), read-only, `--network none` containers (with a secret-scrubbed `shell=False` subprocess mode for containerless CI). Bind `ApprovalRequest` records to `(target_repo, base_branch, head_branch, head_commit_sha, diff_sha256)` and invalidate approvals automatically if workspace files change.
- **Consequences:** Unapproved pushes, stale-diff approvals, QA assertion stripping, and path traversal escapes are deterministically blocked in `ExecutionPolicyEngine`.

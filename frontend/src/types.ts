export interface HealthInfo {
  status: string;
  env: string;
  llm_provider: string;
  llm_model?: string;
  embedding_provider: string;
  embedding_model?: string;
  sandbox_mode: string;
  demo_repo_path?: string;
}

export interface Project {
  id: string;
  name: string;
  repo_url_or_path: string;
  is_remote_github: boolean;
  github_repo_full_name: string | null;
  default_branch: string;
  owner_id: string;
  created_at: string;
}

export interface IndexStatus {
  id?: string | null;
  project_id: string;
  revision_id?: string | null;
  qdrant_collection?: string | null;
  embedding_provider?: string | null;
  embedding_model?: string | null;
  embedding_dimension?: number | null;
  file_count: number;
  chunk_count: number;
  status: string;
  error_message?: string | null;
  completed_at?: string | null;
}

export interface TaskItem {
  task_id: string;
  title: string;
  description: string;
  assigned_role: string;
  depends_on: string[];
  target_paths: string[];
  status: string;
  result_summary?: string | null;
}

export interface ApprovalItem {
  id: string;
  target_repo: string;
  base_branch: string;
  head_branch: string;
  head_commit_sha: string;
  diff_sha256: string;
  pr_title: string;
  pr_body_markdown: string;
  changed_files: string[];
  requested_actions: string[];
  status: string;
  decided_by?: string | null;
  reviewer_note?: string | null;
  created_at: string;
  decided_at?: string | null;
}

export interface CodeCitation {
  path: string;
  line_start: number;
  line_end: number;
  revision_id: string;
  symbol?: string | null;
  score?: number | null;
  rationale?: string;
}

export interface ReviewFinding {
  severity: "blocking" | "warning" | "nit";
  category: string;
  path: string;
  line?: number | null;
  message: string;
  suggested_fix: string;
}

export interface RunDetail {
  id: string;
  project_id: string;
  thread_id: string;
  feature_request: string;
  issue_number: number | null;
  base_branch: string;
  head_branch: string | null;
  base_commit_sha: string | null;
  head_commit_sha: string | null;
  status: string;
  current_agent: string | null;
  pending_questions: string[];
  requirements: {
    summary?: string;
    business_goal?: string;
    in_scope?: string[];
    acceptance_criteria?: Record<string, string>;
  } | null;
  technical_design: {
    architecture_summary?: string;
    citations?: CodeCitation[];
    backend_needed?: boolean;
    frontend_needed?: boolean;
    affected_files?: string[];
    implementation_steps?: string[];
    test_strategy?: string[];
  } | null;
  retrieval_evidence: CodeCitation[];
  changed_files: string[];
  test_report: {
    passed: boolean;
    total_tests: number;
    passed_tests: number;
    failed_tests: number;
    executed_profiles?: string[];
    failure_summaries?: string[];
  } | null;
  review_report: {
    verdict: "approved" | "changes_requested";
    summary: string;
    findings: ReviewFinding[];
  } | null;
  pr_draft: {
    title: string;
    body_markdown: string;
    head_branch: string;
    head_commit_sha: string;
    diff_sha256: string;
  } | null;
  tasks: TaskItem[];
  approvals: ApprovalItem[];
  budget_config: {
    max_agent_iterations?: number;
    max_tool_calls?: number;
    max_repair_attempts?: number;
    max_run_tokens?: number;
    max_run_cost_usd?: number;
  };
  budget_consumed: {
    agent_iterations?: number;
    tool_calls?: number;
    repair_attempts?: number;
    total_tokens?: number;
    estimated_cost_usd?: number;
  };
  pull_request_url: string | null;
  failure_reason: string | null;
  created_at: string;
  updated_at: string;
  completed_at: string | null;
}

export interface RunDiff {
  run_id: string;
  base_commit_sha: string | null;
  head_commit_sha: string | null;
  diff_sha256: string;
  changed_files: string[];
  diff: string;
}

export interface ArtifactItem {
  id: string;
  run_id: string;
  kind: string;
  name: string;
  content_sha256: string;
  size_bytes: number;
  metadata: Record<string, unknown>;
  created_at: string;
}

export interface RunStreamEvent {
  id: string;
  run_id: string;
  sequence_id: number;
  event_type: string;
  agent_role?: string | null;
  task_id?: string | null;
  payload: Record<string, unknown>;
  timestamp: string;
}

export interface ImprovementProposal {
  proposal_id: string;
  title: string;
  category: string;
  impact: string;
  rationale: string;
  affected_files: string[];
  implementation_prompt: string;
}

export interface ChatMessageItem {
  id: string;
  sequence_id: number;
  role: "user" | "assistant";
  content: string;
  citations: CodeCitation[];
  proposals: ImprovementProposal[];
  follow_up_run_id?: string | null;
  timestamp: string;
}

export interface LLMSettings {
  llm_provider: string;
  llm_model: string;
  llm_base_url?: string | null;
  has_api_key: boolean;
}


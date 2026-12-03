import type {
  ArtifactItem,
  ChatMessageItem,
  HealthInfo,
  IndexStatus,
  LLMSettings,
  Project,
  RunDetail,
  RunDiff,
} from "../types";

const API_BASE = import.meta.env.VITE_API_BASE_URL || "";

function buildHeaders(apiKey?: string): HeadersInit {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
  };
  if (apiKey) {
    headers["X-API-Key"] = apiKey;
  }
  return headers;
}

async function requestJson<T>(
  path: string,
  options: RequestInit = {},
  apiKey?: string
): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    ...options,
    headers: {
      ...buildHeaders(apiKey),
      ...(options.headers || {}),
    },
  });
  if (!res.ok) {
    const errBody = await res.json().catch(() => ({}));
    const detail =
      errBody?.detail || errBody?.error?.message || `HTTP ${res.status}`;
    throw new Error(String(detail));
  }
  return res.json() as Promise<T>;
}

export const devsquadApi = {
  getHealth: (apiKey?: string) =>
    requestJson<HealthInfo>("/api/health", {}, apiKey),

  getLLMSettings: (apiKey?: string) =>
    requestJson<LLMSettings>("/api/settings/llm", {}, apiKey),

  updateLLMSettings: (
    payload: {
      llm_provider: string;
      llm_model: string;
      llm_api_key?: string;
      llm_base_url?: string;
    },
    apiKey?: string
  ) =>
    requestJson<LLMSettings>(
      "/api/settings/llm",
      { method: "PUT", body: JSON.stringify(payload) },
      apiKey
    ),

  listProjects: (apiKey?: string) =>
    requestJson<Project[]>("/api/projects", {}, apiKey),

  createProject: (
    payload: {
      name: string;
      repo_url_or_path?: string;
      create_from_scratch?: boolean;
      default_branch: string;
      github_repo_full_name?: string;
    },
    apiKey?: string
  ) =>
    requestJson<Project>(
      "/api/projects",
      { method: "POST", body: JSON.stringify(payload) },
      apiKey
    ),

  triggerIndex: (projectId: string, apiKey?: string) =>
    requestJson<IndexStatus>(
      `/api/projects/${projectId}/index`,
      { method: "POST" },
      apiKey
    ),

  getIndexStatus: (projectId: string, apiKey?: string) =>
    requestJson<IndexStatus>(`/api/projects/${projectId}/index`, {}, apiKey),

  listRuns: (projectId?: string, apiKey?: string) =>
    requestJson<RunDetail[]>(
      projectId ? `/api/runs?project_id=${projectId}` : "/api/runs",
      {},
      apiKey
    ),

  startRun: (
    projectId: string,
    payload: {
      feature_request: string;
      base_branch?: string;
      issue_number?: number;
      budget_overrides?: {
        max_repair_attempts?: number;
        max_tool_calls?: number;
        max_run_cost_usd?: number;
      };
    },
    apiKey?: string
  ) =>
    requestJson<RunDetail>(
      `/api/projects/${projectId}/runs`,
      { method: "POST", body: JSON.stringify(payload) },
      apiKey
    ),

  getRun: (runId: string, apiKey?: string) =>
    requestJson<RunDetail>(`/api/runs/${runId}`, {}, apiKey),

  getRunDiff: (runId: string, apiKey?: string) =>
    requestJson<RunDiff>(`/api/runs/${runId}/diff`, {}, apiKey),

  listArtifacts: (runId: string, apiKey?: string) =>
    requestJson<ArtifactItem[]>(`/api/runs/${runId}/artifacts`, {}, apiKey),

  readArtifact: (runId: string, artifactId: string, apiKey?: string) =>
    requestJson<{ id: string; name: string; kind: string; content: string }>(
      `/api/runs/${runId}/artifacts/${artifactId}`,
      {},
      apiKey
    ),

  submitClarification: (runId: string, answer: string, apiKey?: string) =>
    requestJson<RunDetail>(
      `/api/runs/${runId}/input`,
      { method: "POST", body: JSON.stringify({ answer }) },
      apiKey
    ),

  submitApproval: (
    runId: string,
    approvalId: string,
    payload: {
      decision: "approve" | "request_changes" | "reject";
      note?: string;
      skip_remote_push?: boolean;
    },
    apiKey?: string
  ) =>
    requestJson<RunDetail>(
      `/api/runs/${runId}/approvals/${approvalId}`,
      { method: "POST", body: JSON.stringify(payload) },
      apiKey
    ),

  cancelRun: (runId: string, apiKey?: string) =>
    requestJson<RunDetail>(
      `/api/runs/${runId}/cancel`,
      { method: "POST" },
      apiKey
    ),

  resumeRun: (runId: string, apiKey?: string) =>
    requestJson<RunDetail>(
      `/api/runs/${runId}/resume`,
      { method: "POST" },
      apiKey
    ),

  listWorkspaceFiles: (runId: string, apiKey?: string) =>
    requestJson<{ run_id: string; files: string[] }>(
      `/api/runs/${runId}/files`,
      {},
      apiKey
    ),

  readWorkspaceFile: (runId: string, path: string, apiKey?: string) =>
    requestJson<{ path: string; content: string; truncated: boolean }>(
      `/api/runs/${runId}/files/content?path=${encodeURIComponent(path)}`,
      {},
      apiKey
    ),

  listMessages: (runId: string, apiKey?: string) =>
    requestJson<ChatMessageItem[]>(`/api/runs/${runId}/messages`, {}, apiKey),

  sendMessage: (
    runId: string,
    payload: { message: string; mode?: "auto" | "consult" | "modify" },
    apiKey?: string
  ) =>
    requestJson<ChatMessageItem>(
      `/api/runs/${runId}/messages`,
      { method: "POST", body: JSON.stringify(payload) },
      apiKey
    ),
};

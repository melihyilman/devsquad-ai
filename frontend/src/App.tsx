import React, { useCallback, useEffect, useState } from "react";
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  Code2,
  Database,
  ExternalLink,
  FileCode,
  FolderGit2,
  GitPullRequest,
  Play,
  RefreshCw,
  ShieldAlert,
  Sparkles,
  XCircle,
} from "lucide-react";
import { devsquadApi } from "./api/client";
import { AgentPipelineBar } from "./components/AgentPipelineBar";
import { DiffViewer } from "./components/DiffViewer";
import { SquadChatStudio } from "./components/SquadChatStudio";
import { useRunEventStream } from "./hooks/useRunEventStream";
import type {
  ArtifactItem,
  HealthInfo,
  IndexStatus,
  Project,
  RunDetail,
  RunDiff,
} from "./types";

const DEMO_COUPON_PROMPT = `Implement percentage-based discount coupons during checkout.
Validate coupon expiration dates, usage limits and minimum order values.
Persist coupon usage, expose the necessary API endpoints, update the React
checkout UI, and add automated tests. Follow the existing architecture.`;

type ActiveTab = "timeline" | "design" | "diff" | "files" | "qa";

export function App() {
  const [health, setHealth] = useState<HealthInfo | null>(null);
  const [showModelModal, setShowModelModal] = useState(false);
  const [modelProvider, setModelProvider] = useState("fake_scripted");
  const [modelName, setModelName] = useState("gemini-2.5-pro");
  const [modelApiKey, setModelApiKey] = useState("");
  const [createFromScratch, setCreateFromScratch] = useState(true);
  const [workspaceFiles, setWorkspaceFiles] = useState<string[]>([]);
  const [selectedFileContent, setSelectedFileContent] = useState<{
    path: string;
    content: string;
  } | null>(null);
  const [projects, setProjects] = useState<Project[]>([]);
  const [selectedProjectId, setSelectedProjectId] = useState<string | null>(null);
  const [indexStatus, setIndexStatus] = useState<IndexStatus | null>(null);
  const [runs, setRuns] = useState<RunDetail[]>([]);
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);
  const [activeRun, setActiveRun] = useState<RunDetail | null>(null);
  const [runDiff, setRunDiff] = useState<RunDiff | null>(null);
  const [artifacts, setArtifacts] = useState<ArtifactItem[]>([]);
  const [artifactPreview, setArtifactPreview] = useState<{
    name: string;
    content: string;
  } | null>(null);
  const [activeTab, setActiveTab] = useState<ActiveTab>("timeline");
  const [errorBanner, setErrorBanner] = useState<string | null>(null);

  // Forms
  const [newProjName, setNewProjName] = useState("");
  const [newProjPath, setNewProjPath] = useState("");
  const [newProjBranch, setNewProjBranch] = useState("main");
  const [featurePrompt, setFeaturePrompt] = useState("");
  const [clarificationText, setClarificationText] = useState("");
  const [approvalNote, setApprovalNote] = useState("");
  const [skipRemotePush, setSkipRemotePush] = useState(false);

  const refreshProjects = useCallback(async () => {
    try {
      const list = await devsquadApi.listProjects();
      setProjects(list);
      if (!selectedProjectId && list.length > 0) {
        setSelectedProjectId(list[0].id);
      }
    } catch (err) {
      setErrorBanner((err as Error).message);
    }
  }, [selectedProjectId]);

  const refreshActiveRun = useCallback(async () => {
    if (!selectedRunId) return;
    try {
      const [detail, diff, arts, filesResp] = await Promise.all([
        devsquadApi.getRun(selectedRunId),
        devsquadApi.getRunDiff(selectedRunId),
        devsquadApi.listArtifacts(selectedRunId),
        devsquadApi.listWorkspaceFiles(selectedRunId),
      ]);
      setActiveRun(detail);
      setRunDiff(diff);
      setArtifacts(arts);
      setWorkspaceFiles(filesResp.files || []);
    } catch (err) {
      setErrorBanner((err as Error).message);
    }
  }, [selectedRunId]);

  const { events, connected } = useRunEventStream(
    selectedRunId,
    refreshActiveRun
  );

  useEffect(() => {
    void devsquadApi.getHealth().then(setHealth).catch(() => null);
    void refreshProjects();
  }, [refreshProjects]);

  useEffect(() => {
    if (!selectedProjectId) return;
    void devsquadApi
      .getIndexStatus(selectedProjectId)
      .then(setIndexStatus)
      .catch(() => null);
    void devsquadApi
      .listRuns(selectedProjectId)
      .then((rList) => {
        setRuns(rList);
        if (rList.length > 0 && !selectedRunId) {
          setSelectedRunId(rList[0].id);
        }
      })
      .catch(() => null);
  }, [selectedProjectId, selectedRunId]);

  useEffect(() => {
    void refreshActiveRun();
  }, [refreshActiveRun]);

  const handleCreateProject = async (e: React.FormEvent) => {
    e.preventDefault();
    setErrorBanner(null);
    try {
      const created = await devsquadApi.createProject({
        name: newProjName,
        repo_url_or_path: createFromScratch ? "" : newProjPath,
        create_from_scratch: createFromScratch,
        default_branch: newProjBranch || "main",
      });
      setProjects((prev) => [created, ...prev]);
      setSelectedProjectId(created.id);
      setNewProjName("");
      setNewProjPath("");
    } catch (err) {
      setErrorBanner((err as Error).message);
    }
  };

  const handleSaveModelSettings = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      await devsquadApi.updateLLMSettings({
        llm_provider: modelProvider,
        llm_model: modelName,
        llm_api_key: modelApiKey || undefined,
      });
      const h = await devsquadApi.getHealth();
      setHealth(h);
      setModelApiKey("");
      setShowModelModal(false);
    } catch (err) {
      setErrorBanner((err as Error).message);
    }
  };

  const handleTriggerIndex = async () => {
    if (!selectedProjectId) return;
    setErrorBanner(null);
    try {
      const st = await devsquadApi.triggerIndex(selectedProjectId);
      setIndexStatus(st);
    } catch (err) {
      setErrorBanner((err as Error).message);
    }
  };

  const handleStartRun = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedProjectId || !featurePrompt.trim()) return;
    setErrorBanner(null);
    try {
      const created = await devsquadApi.startRun(selectedProjectId, {
        feature_request: featurePrompt,
      });
      setRuns((prev) => [created, ...prev]);
      setSelectedRunId(created.id);
      setActiveRun(created);
      setFeaturePrompt("");
    } catch (err) {
      setErrorBanner((err as Error).message);
    }
  };

  const handleClarificationSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeRun || !clarificationText.trim()) return;
    try {
      await devsquadApi.submitClarification(activeRun.id, clarificationText);
      setClarificationText("");
      await refreshActiveRun();
    } catch (err) {
      setErrorBanner((err as Error).message);
    }
  };

  const handleApprovalDecision = async (
    approvalId: string,
    decision: "approve" | "request_changes" | "reject"
  ) => {
    if (!activeRun) return;
    try {
      await devsquadApi.submitApproval(activeRun.id, approvalId, {
        decision,
        note: approvalNote,
        skip_remote_push: skipRemotePush,
      });
      setApprovalNote("");
      await refreshActiveRun();
    } catch (err) {
      setErrorBanner((err as Error).message);
    }
  };

  const pendingApproval = activeRun?.approvals.find(
    (a) => a.status === "pending"
  );

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100">
      {/* Header */}
      <header className="border-b border-slate-800 bg-slate-900/80 backdrop-blur">
        <div className="mx-auto flex max-w-7xl items-center justify-between px-6 py-4">
          <div className="flex items-center gap-3">
            <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-indigo-600 shadow-lg shadow-indigo-600/30">
              <Sparkles className="h-5 w-5 text-white" />
            </div>
            <div>
              <h1 className="text-lg font-bold tracking-tight text-white">
                DevSquad AI
              </h1>
              <p className="text-xs text-slate-400">
                Stateful Multi-Agent Software Engineering Platform • LangGraph + Qdrant RAG + HITL PRs
              </p>
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-2 text-xs">
            {health && (
              <button
                type="button"
                onClick={() => {
                  setModelProvider(health.llm_provider);
                  setModelName(health.llm_model || "gemini-2.5-pro");
                  setShowModelModal(true);
                }}
                className="rounded-full border border-slate-700 bg-slate-900 px-3 py-1 font-mono text-[11px] text-slate-300 hover:border-indigo-500"
              >
                LLM: <strong className="text-indigo-300">{health.llm_provider}</strong> • Embed:{" "}
                <strong className="text-emerald-300">{health.embedding_provider}</strong> • Configure
              </button>
            )}
            <span
              className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1 ${
                connected
                  ? "border-emerald-500/40 bg-emerald-950/40 text-emerald-300"
                  : "border-slate-700 bg-slate-900 text-slate-400"
              }`}
            >
              <span
                className={`h-2 w-2 rounded-full ${
                  connected ? "animate-pulse bg-emerald-400" : "bg-slate-600"
                }`}
              />
              SSE {connected ? "Live" : "Idle"}
            </span>
          </div>
        </div>
      </header>

      {showModelModal && (
        <div className="mx-auto mt-4 max-w-7xl px-6">
          <form
            onSubmit={handleSaveModelSettings}
            className="flex flex-wrap items-end gap-3 rounded-xl border border-indigo-500/40 bg-slate-900 p-4 text-xs"
          >
            <div>
              <label className="block text-slate-400">Provider</label>
              <select
                value={modelProvider}
                onChange={(e) => setModelProvider(e.target.value)}
                className="mt-1 rounded border border-slate-700 bg-slate-950 px-3 py-1.5 text-white"
              >
                <option value="gemini">gemini</option>
                <option value="openai">openai</option>
                <option value="anthropic">anthropic</option>
                <option value="ollama">ollama (local)</option>
                <option value="openai_compatible">openai_compatible</option>
                <option value="fake_scripted">fake_scripted (offline demo)</option>
              </select>
            </div>
            <div>
              <label className="block text-slate-400">Model Name</label>
              <input
                type="text"
                value={modelName}
                onChange={(e) => setModelName(e.target.value)}
                className="mt-1 rounded border border-slate-700 bg-slate-950 px-3 py-1.5 text-white"
              />
            </div>
            <div className="flex-1 min-w-52">
              <label className="block text-slate-400">API Key (leave blank for Ollama)</label>
              <input
                type="password"
                value={modelApiKey}
                onChange={(e) => setModelApiKey(e.target.value)}
                placeholder="AIza... / sk-..."
                className="mt-1 w-full rounded border border-slate-700 bg-slate-950 px-3 py-1.5 text-white"
              />
            </div>
            <button
              type="submit"
              className="rounded-lg bg-indigo-600 px-4 py-1.5 font-semibold text-white hover:bg-indigo-500"
            >
              Save Provider
            </button>
            <button
              type="button"
              onClick={() => setShowModelModal(false)}
              className="rounded-lg border border-slate-700 px-3 py-1.5 text-slate-300"
            >
              Close
            </button>
          </form>
        </div>
      )}

      {errorBanner && (
        <div className="mx-auto mt-4 max-w-7xl px-6">
          <div className="flex items-center justify-between rounded-lg border border-rose-500/40 bg-rose-950/40 px-4 py-3 text-sm text-rose-200">
            <span className="flex items-center gap-2">
              <AlertTriangle className="h-4 w-4 text-rose-400" />
              {errorBanner}
            </span>
            <button
              onClick={() => setErrorBanner(null)}
              className="text-xs underline hover:text-white"
            >
              Dismiss
            </button>
          </div>
        </div>
      )}

      <main className="mx-auto grid max-w-7xl grid-cols-1 gap-6 px-6 py-6 lg:grid-cols-12">
        {/* Left Sidebar: Projects, Code RAG Index, & Run Launcher */}
        <aside className="space-y-6 lg:col-span-4">
          {/* Register Project */}
          <section className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
            <h2 className="flex items-center gap-2 text-sm font-semibold text-white">
              <FolderGit2 className="h-4 w-4 text-indigo-400" />
              Projects & Repositories
            </h2>

            {projects.length > 0 && (
              <div className="mt-3 space-y-1.5">
                {projects.map((p) => (
                  <button
                    key={p.id}
                    onClick={() => {
                      setSelectedProjectId(p.id);
                      setSelectedRunId(null);
                      setActiveRun(null);
                    }}
                    className={`w-full rounded-lg border px-3 py-2 text-left text-xs transition ${
                      p.id === selectedProjectId
                        ? "border-indigo-500 bg-indigo-950/40 text-white"
                        : "border-slate-800 bg-slate-950/50 text-slate-300 hover:border-slate-700"
                    }`}
                  >
                    <div className="font-semibold">{p.name}</div>
                    <div className="truncate font-mono text-[11px] text-slate-400">
                      {p.repo_url_or_path}
                    </div>
                  </button>
                ))}
              </div>
            )}

            <form onSubmit={handleCreateProject} className="mt-4 space-y-2.5 border-t border-slate-800 pt-3">
              <div className="flex gap-1 rounded-lg border border-slate-800 bg-slate-950 p-1 text-[11px]">
                <button
                  type="button"
                  onClick={() => setCreateFromScratch(true)}
                  className={`flex-1 rounded py-1 font-medium ${
                    createFromScratch ? "bg-indigo-600 text-white" : "text-slate-400"
                  }`}
                >
                  New From Scratch
                </button>
                <button
                  type="button"
                  onClick={() => setCreateFromScratch(false)}
                  className={`flex-1 rounded py-1 font-medium ${
                    !createFromScratch ? "bg-indigo-600 text-white" : "text-slate-400"
                  }`}
                >
                  Existing Repo / URL
                </button>
              </div>
              {!createFromScratch && health?.demo_repo_path && (
                <button
                  type="button"
                  onClick={() => {
                    setNewProjName("demo-ecommerce");
                    setNewProjPath(health.demo_repo_path || "");
                    setNewProjBranch("main");
                  }}
                  className="w-full rounded-md border border-indigo-500/30 bg-indigo-950/30 px-2.5 py-1 text-[11px] text-indigo-300 hover:bg-indigo-900/40"
                >
                  Quick-Fill Built-in Demo E-Commerce Repo
                </button>
              )}
              <input
                type="text"
                placeholder="Project name (e.g. flappy-bird or demo-ecommerce)"
                value={newProjName}
                onChange={(e) => setNewProjName(e.target.value)}
                className="w-full rounded-lg border border-slate-800 bg-slate-950 px-3 py-1.5 text-xs text-white placeholder-slate-500 focus:border-indigo-500 focus:outline-none"
                required
              />
              {!createFromScratch && (
                <input
                  type="text"
                  placeholder="GitHub HTTPS URL or allowed local path"
                  value={newProjPath}
                  onChange={(e) => setNewProjPath(e.target.value)}
                  className="w-full rounded-lg border border-slate-800 bg-slate-950 px-3 py-1.5 text-xs text-white placeholder-slate-500 focus:border-indigo-500 focus:outline-none"
                  required
                />
              )}
              <div className="flex gap-2">
                <input
                  type="text"
                  placeholder="Branch (main)"
                  value={newProjBranch}
                  onChange={(e) => setNewProjBranch(e.target.value)}
                  className="w-28 rounded-lg border border-slate-800 bg-slate-950 px-3 py-1.5 text-xs text-white focus:border-indigo-500 focus:outline-none"
                />
                <button
                  type="submit"
                  className="flex-1 rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-indigo-500"
                >
                  Add Repository
                </button>
              </div>
            </form>
          </section>

          {/* Qdrant Code RAG Status */}
          {selectedProjectId && (
            <section className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
              <div className="flex items-center justify-between">
                <h2 className="flex items-center gap-2 text-sm font-semibold text-white">
                  <Database className="h-4 w-4 text-emerald-400" />
                  Qdrant Code RAG Index
                </h2>
                <button
                  onClick={handleTriggerIndex}
                  className="inline-flex items-center gap-1 rounded-md border border-slate-700 bg-slate-800 px-2.5 py-1 text-xs text-slate-200 hover:bg-slate-700"
                >
                  <RefreshCw className="h-3 w-3" />
                  Index / Reindex
                </button>
              </div>
              <div className="mt-3 grid grid-cols-2 gap-2 text-xs">
                <div className="rounded bg-slate-950/70 p-2">
                  <span className="text-slate-500">Status</span>
                  <div className="font-semibold uppercase text-emerald-300">
                    {indexStatus?.status || "not_indexed"}
                  </div>
                </div>
                <div className="rounded bg-slate-950/70 p-2">
                  <span className="text-slate-500">Chunks / Files</span>
                  <div className="font-mono text-slate-200">
                    {indexStatus?.chunk_count ?? 0} / {indexStatus?.file_count ?? 0}
                  </div>
                </div>
              </div>
            </section>
          )}

          {/* Launch Feature Request */}
          {selectedProjectId && (
            <section className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
              <div className="flex items-center justify-between">
                <h2 className="flex items-center gap-2 text-sm font-semibold text-white">
                  <Play className="h-4 w-4 text-indigo-400" />
                  New Engineering Run
                </h2>
                <button
                  type="button"
                  onClick={() => setFeaturePrompt(DEMO_COUPON_PROMPT)}
                  className="text-[11px] text-indigo-300 underline hover:text-indigo-200"
                >
                  Load Coupon Prompt
                </button>
              </div>
              <form onSubmit={handleStartRun} className="mt-3 space-y-3">
                <textarea
                  rows={4}
                  placeholder="Describe the feature request or bug fix in natural language..."
                  value={featurePrompt}
                  onChange={(e) => setFeaturePrompt(e.target.value)}
                  className="w-full rounded-lg border border-slate-800 bg-slate-950 p-3 text-xs text-white placeholder-slate-500 focus:border-indigo-500 focus:outline-none"
                  required
                />
                <button
                  type="submit"
                  className="w-full rounded-lg bg-emerald-600 px-4 py-2 text-xs font-semibold text-white shadow hover:bg-emerald-500"
                >
                  Launch DevSquad Workflow
                </button>
              </form>

              {runs.length > 0 && (
                <div className="mt-4 space-y-1.5 border-t border-slate-800 pt-3">
                  <div className="text-xs font-medium text-slate-400">
                    Recent Runs
                  </div>
                  {runs.map((r) => (
                    <button
                      key={r.id}
                      onClick={() => setSelectedRunId(r.id)}
                      className={`w-full rounded-lg border px-3 py-2 text-left text-xs ${
                        r.id === selectedRunId
                          ? "border-indigo-500 bg-indigo-950/40"
                          : "border-slate-800 bg-slate-950/50"
                      }`}
                    >
                      <div className="flex items-center justify-between">
                        <span className="font-mono text-[11px] text-slate-400">
                          #{r.id.slice(0, 8)}
                        </span>
                        <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] font-semibold uppercase text-indigo-300">
                          {r.status}
                        </span>
                      </div>
                      <div className="mt-1 truncate text-slate-200">
                        {r.feature_request}
                      </div>
                    </button>
                  ))}
                </div>
              )}
            </section>
          )}
        </aside>

        {/* Main Run Mission Control */}
        <section className="space-y-6 lg:col-span-8">
          {!activeRun ? (
            <div className="flex h-96 flex-col items-center justify-center rounded-xl border border-dashed border-slate-800 bg-slate-900/30 p-8 text-center">
              <Code2 className="h-10 w-10 text-slate-600" />
              <h3 className="mt-3 text-base font-semibold text-slate-300">
                Select a Repository & Launch a Feature Request
              </h3>
              <p className="mt-1 max-w-md text-xs text-slate-500">
                DevSquad AI will index the codebase into Qdrant, analyze requirements, design grounded changes, apply sandboxed patches, run automated QA, review the diff, and pause for human approval before creating a GitHub PR.
              </p>
            </div>
          ) : (
            <>
              {/* Run Header & Telemetry */}
              <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-5 space-y-4">
                <div className="flex flex-wrap items-start justify-between gap-4">
                  <div>
                    <div className="flex items-center gap-2.5">
                      <span className="rounded-md bg-indigo-500/20 px-2.5 py-1 text-xs font-bold uppercase text-indigo-300">
                        {activeRun.status}
                      </span>
                      <span className="font-mono text-xs text-slate-400">
                        Run {activeRun.id.slice(0, 8)} • Base {activeRun.base_branch}
                        {activeRun.base_commit_sha
                          ? ` (${activeRun.base_commit_sha.slice(0, 7)})`
                          : ""}
                      </span>
                    </div>
                    <p className="mt-2 text-sm text-slate-100">
                      {activeRun.feature_request}
                    </p>
                  </div>

                  <div className="flex items-center gap-2">
                    {activeRun.pull_request_url && (
                      <a
                        href={activeRun.pull_request_url}
                        target="_blank"
                        rel="noreferrer"
                        className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-500"
                      >
                        <GitPullRequest className="h-3.5 w-3.5" />
                        View GitHub PR
                        <ExternalLink className="h-3 w-3" />
                      </a>
                    )}
                    {!["completed", "failed", "blocked", "cancelled"].includes(
                      activeRun.status
                    ) && (
                      <button
                        onClick={() =>
                          devsquadApi
                            .cancelRun(activeRun.id)
                            .then(refreshActiveRun)
                        }
                        className="rounded-lg border border-rose-500/40 bg-rose-950/40 px-3 py-1.5 text-xs font-medium text-rose-300 hover:bg-rose-900/50"
                      >
                        Cancel Run
                      </button>
                    )}
                    {["failed", "blocked", "cancelled"].includes(
                      activeRun.status
                    ) && (
                      <button
                        onClick={() =>
                          devsquadApi
                            .resumeRun(activeRun.id)
                            .then(refreshActiveRun)
                        }
                        className="rounded-lg border border-indigo-500/40 bg-indigo-950/40 px-3 py-1.5 text-xs font-medium text-indigo-300 hover:bg-indigo-900/50"
                      >
                        Resume Checkpoint
                      </button>
                    )}
                  </div>
                </div>

                <AgentPipelineBar run={activeRun} />

                {/* Budget & Telemetry Metrics */}
                <div className="grid grid-cols-2 gap-3 border-t border-slate-800 pt-3 text-xs sm:grid-cols-4">
                  <div className="rounded-lg bg-slate-950/70 p-2.5">
                    <span className="text-slate-500">Tool Calls</span>
                    <div className="mt-0.5 font-mono font-semibold text-slate-200">
                      {activeRun.budget_consumed.tool_calls ?? 0} /{" "}
                      {activeRun.budget_config.max_tool_calls ?? 80}
                    </div>
                  </div>
                  <div className="rounded-lg bg-slate-950/70 p-2.5">
                    <span className="text-slate-500">Repair Cycles</span>
                    <div className="mt-0.5 font-mono font-semibold text-slate-200">
                      {activeRun.budget_consumed.repair_attempts ?? 0} /{" "}
                      {activeRun.budget_config.max_repair_attempts ?? 3}
                    </div>
                  </div>
                  <div className="rounded-lg bg-slate-950/70 p-2.5">
                    <span className="text-slate-500">Tokens Used</span>
                    <div className="mt-0.5 font-mono font-semibold text-slate-200">
                      {(activeRun.budget_consumed.total_tokens ?? 0).toLocaleString()}
                    </div>
                  </div>
                  <div className="rounded-lg bg-slate-950/70 p-2.5">
                    <span className="text-slate-500">Est. Cost (USD)</span>
                    <div className="mt-0.5 font-mono font-semibold text-emerald-300">
                      ${(activeRun.budget_consumed.estimated_cost_usd ?? 0).toFixed(4)} / $
                      {(activeRun.budget_config.max_run_cost_usd ?? 5).toFixed(2)}
                    </div>
                  </div>
                </div>

                {activeRun.failure_reason && (
                  <div className="rounded-lg border border-rose-500/30 bg-rose-950/30 p-3 text-xs text-rose-200">
                    <strong>Run Status Note:</strong> {activeRun.failure_reason}
                  </div>
                )}
              </div>

              {/* Clarification Interrupt Prompt */}
              {activeRun.status === "awaiting_input" && (
                <div className="rounded-xl border border-amber-500/50 bg-amber-950/25 p-5">
                  <h3 className="flex items-center gap-2 text-sm font-semibold text-amber-300">
                    <AlertTriangle className="h-4 w-4" />
                    Product Owner Clarification Needed
                  </h3>
                  <ul className="mt-2 list-disc space-y-1 pl-5 text-xs text-amber-100">
                    {activeRun.pending_questions.map((q, i) => (
                      <li key={i}>{q}</li>
                    ))}
                  </ul>
                  <form onSubmit={handleClarificationSubmit} className="mt-3 flex gap-2">
                    <input
                      type="text"
                      value={clarificationText}
                      onChange={(e) => setClarificationText(e.target.value)}
                      placeholder="Provide clarification to resume workflow..."
                      className="flex-1 rounded-lg border border-amber-500/40 bg-slate-950 px-3 py-2 text-xs text-white"
                      required
                    />
                    <button
                      type="submit"
                      className="rounded-lg bg-amber-500 px-4 py-2 text-xs font-semibold text-slate-950 hover:bg-amber-400"
                    >
                      Submit & Resume
                    </button>
                  </form>
                </div>
              )}

              {/* Cryptographic Human-in-the-Loop Approval Gate */}
              {activeRun.status === "awaiting_approval" && pendingApproval && (
                <div className="rounded-xl border-2 border-emerald-500/50 bg-emerald-950/20 p-5 space-y-3">
                  <div className="flex items-center justify-between">
                    <h3 className="flex items-center gap-2 text-sm font-bold text-emerald-300">
                      <ShieldAlert className="h-5 w-5" />
                      Human Approval Required Before External Git Push / PR
                    </h3>
                    <span className="font-mono text-xs text-emerald-400">
                      Commit {pendingApproval.head_commit_sha.slice(0, 8)}
                    </span>
                  </div>
                  <div className="grid grid-cols-1 gap-2 rounded-lg bg-slate-950/80 p-3 font-mono text-xs text-slate-300 sm:grid-cols-2">
                    <div>Repo: {pendingApproval.target_repo}</div>
                    <div>
                      Branch: {pendingApproval.base_branch} ←{" "}
                      <strong className="text-indigo-300">
                        {pendingApproval.head_branch}
                      </strong>
                    </div>
                    <div className="sm:col-span-2 truncate">
                      Approved Diff SHA-256: {pendingApproval.diff_sha256}
                    </div>
                  </div>
                  <div className="text-xs text-slate-200">
                    <strong>PR Title:</strong> {pendingApproval.pr_title}
                  </div>
                  <input
                    type="text"
                    value={approvalNote}
                    onChange={(e) => setApprovalNote(e.target.value)}
                    placeholder="Optional reviewer note or change request instructions..."
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white"
                  />
                  <label className="flex items-center gap-2 text-xs text-slate-300">
                    <input
                      type="checkbox"
                      checked={skipRemotePush}
                      onChange={(e) => setSkipRemotePush(e.target.checked)}
                    />
                    Approve local branch/commit only (skip remote GitHub push/PR for local-only demo)
                  </label>
                  <div className="flex flex-wrap gap-2.5 pt-1">
                    <button
                      onClick={() =>
                        handleApprovalDecision(pendingApproval.id, "approve")
                      }
                      className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-4 py-2 text-xs font-semibold text-white hover:bg-emerald-500"
                    >
                      <CheckCircle2 className="h-4 w-4" />
                      Approve Exact Diff & Proceed
                    </button>
                    <button
                      onClick={() =>
                        handleApprovalDecision(
                          pendingApproval.id,
                          "request_changes"
                        )
                      }
                      className="rounded-lg border border-amber-500/50 bg-amber-950/40 px-4 py-2 text-xs font-semibold text-amber-200 hover:bg-amber-900/50"
                    >
                      Request Agent Changes
                    </button>
                    <button
                      onClick={() =>
                        handleApprovalDecision(pendingApproval.id, "reject")
                      }
                      className="inline-flex items-center gap-1.5 rounded-lg border border-rose-500/50 bg-rose-950/40 px-4 py-2 text-xs font-semibold text-rose-200 hover:bg-rose-900/50"
                    >
                      <XCircle className="h-4 w-4" />
                      Reject (Keep Local Patch Only)
                    </button>
                  </div>
                </div>
              )}

              {/* Interactive Multi-Turn Squad Discussion, UI/UX Brainstorm & Code Fix Studio */}
              <SquadChatStudio
                runId={activeRun.id}
                onRunChanged={() => void refreshActiveRun()}
                onSelectFollowUpRun={(newId) => setSelectedRunId(newId)}
              />

              {/* Navigation Tabs */}
              <div className="flex border-b border-slate-800 text-xs font-semibold">
                {(
                  [
                    ["timeline", "Live Activity & Tasks"],
                    ["design", "Requirements, Design & RAG"],
                    ["diff", `Code Diff & Review (${activeRun.changed_files.length})`],
                    ["files", `Workspace Files (${workspaceFiles.length})`],
                    ["qa", `QA & Artifacts (${artifacts.length})`],
                  ] as const
                ).map(([tabKey, label]) => (
                  <button
                    key={tabKey}
                    onClick={() => setActiveTab(tabKey)}
                    className={`border-b-2 px-4 py-2.5 transition ${
                      activeTab === tabKey
                        ? "border-indigo-500 text-indigo-300"
                        : "border-transparent text-slate-400 hover:text-slate-200"
                    }`}
                  >
                    {label}
                  </button>
                ))}
              </div>

              {/* Tab Panels */}
              {activeTab === "timeline" && (
                <div className="grid grid-cols-1 gap-4 md:grid-cols-12">
                  <div className="space-y-2 md:col-span-5">
                    <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                      Task Dependency Graph
                    </h4>
                    {activeRun.tasks.length === 0 ? (
                      <div className="rounded-lg border border-slate-800 bg-slate-900/40 p-4 text-xs text-slate-500">
                        Tasks will appear once Product Owner & Architect complete analysis.
                      </div>
                    ) : (
                      activeRun.tasks.map((t) => (
                        <div
                          key={t.task_id}
                          className="rounded-lg border border-slate-800 bg-slate-900/60 p-3 text-xs"
                        >
                          <div className="flex items-center justify-between">
                            <span className="font-mono text-indigo-300">
                              {t.task_id}
                            </span>
                            <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] uppercase">
                              {t.status}
                            </span>
                          </div>
                          <div className="mt-1 font-medium text-slate-100">
                            {t.title}
                          </div>
                          <div className="mt-1 text-[11px] text-slate-400">
                            Role: {t.assigned_role}
                            {t.depends_on.length > 0 &&
                              ` • Depends on: ${t.depends_on.join(", ")}`}
                          </div>
                        </div>
                      ))
                    )}
                  </div>

                  <div className="space-y-2 md:col-span-7">
                    <h4 className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-slate-400">
                      <Activity className="h-3.5 w-3.5 text-indigo-400" />
                      Live Replayable Event Stream ({events.length})
                    </h4>
                    <div className="max-h-[460px] space-y-1.5 overflow-y-auto rounded-lg border border-slate-800 bg-slate-950 p-3 font-mono text-xs">
                      {events.map((ev) => (
                        <div
                          key={ev.sequence_id}
                          className="border-b border-slate-900 pb-1.5 last:border-none"
                        >
                          <span className="text-slate-600">#{ev.sequence_id} </span>
                          <span className="font-semibold text-indigo-300">
                            {ev.event_type}
                          </span>
                          {ev.agent_role && (
                            <span className="ml-1.5 rounded bg-slate-800 px-1.5 py-0.5 text-[10px] text-emerald-300">
                              {ev.agent_role}
                            </span>
                          )}
                          <div className="mt-0.5 break-all text-[11px] text-slate-400">
                            {JSON.stringify(ev.payload)}
                          </div>
                        </div>
                      ))}
                    </div>
                  </div>
                </div>
              )}

              {activeTab === "design" && (
                <div className="space-y-4">
                  {activeRun.requirements && (
                    <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 text-xs space-y-2">
                      <h4 className="font-semibold text-indigo-300">
                        Requirements & Acceptance Criteria
                      </h4>
                      <p className="text-slate-200">
                        {activeRun.requirements.summary}
                      </p>
                      <div className="space-y-1 pt-1">
                        {Object.entries(
                          activeRun.requirements.acceptance_criteria || {}
                        ).map(([k, v]) => (
                          <div
                            key={k}
                            className="rounded bg-slate-950/70 px-3 py-1.5 text-slate-300"
                          >
                            <strong className="text-emerald-400">{k}:</strong> {v}
                          </div>
                        ))}
                      </div>
                    </div>
                  )}

                  {activeRun.technical_design && (
                    <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 text-xs space-y-3">
                      <h4 className="font-semibold text-indigo-300">
                        Software Architect Technical Design
                      </h4>
                      <p className="text-slate-200">
                        {activeRun.technical_design.architecture_summary}
                      </p>
                      <div>
                        <div className="mb-1.5 font-semibold text-slate-400">
                          Grounded Code RAG Citations
                        </div>
                        <div className="flex flex-wrap gap-2">
                          {(activeRun.technical_design.citations || []).map(
                            (cit, i) => (
                              <span
                                key={i}
                                className="inline-flex items-center gap-1 rounded border border-slate-700 bg-slate-950 px-2.5 py-1 font-mono text-[11px] text-emerald-300"
                              >
                                <FileCode className="h-3 w-3" />
                                {cit.path}:{cit.line_start}-{cit.line_end}
                                {cit.symbol ? ` (${cit.symbol})` : ""}
                              </span>
                            )
                          )}
                        </div>
                      </div>
                    </div>
                  )}
                </div>
              )}

              {activeTab === "diff" && (
                <DiffViewer
                  diff={runDiff?.diff || ""}
                  diffSha256={runDiff?.diff_sha256 || ""}
                  changedFiles={runDiff?.changed_files || activeRun.changed_files}
                  findings={activeRun.review_report?.findings || []}
                />
              )}

              {activeTab === "files" && (
                <div className="grid grid-cols-1 gap-4 md:grid-cols-12">
                  <div className="space-y-1.5 md:col-span-4">
                    <h4 className="text-xs font-semibold uppercase text-slate-400">
                      Workspace File Tree
                    </h4>
                    {workspaceFiles.map((fPath) => (
                      <button
                        key={fPath}
                        type="button"
                        onClick={async () => {
                          const data = await devsquadApi.readWorkspaceFile(
                            activeRun.id,
                            fPath
                          );
                          setSelectedFileContent({
                            path: data.path,
                            content: data.content,
                          });
                        }}
                        className="w-full truncate rounded border border-slate-800 bg-slate-900/60 px-3 py-1.5 text-left font-mono text-xs text-indigo-300 hover:border-indigo-500"
                      >
                        {fPath}
                      </button>
                    ))}
                  </div>
                  <div className="md:col-span-8">
                    {selectedFileContent ? (
                      <div className="rounded-lg border border-slate-800 bg-slate-950 p-3 font-mono text-xs">
                        <div className="mb-2 font-semibold text-emerald-300">
                          {selectedFileContent.path}
                        </div>
                        <pre className="max-h-[480px] overflow-auto whitespace-pre-wrap text-[11px] text-slate-200">
                          {selectedFileContent.content}
                        </pre>
                      </div>
                    ) : (
                      <div className="rounded-lg border border-slate-800 bg-slate-900/40 p-6 text-center text-xs text-slate-500">
                        Select any file on the left to inspect its live source code in the workspace.
                      </div>
                    )}
                  </div>
                </div>
              )}

              {activeTab === "qa" && (
                <div className="space-y-4">
                  {activeRun.test_report && (
                    <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 text-xs">
                      <div className="flex items-center justify-between">
                        <h4 className="font-semibold text-white">
                          Sandbox QA Execution Report
                        </h4>
                        <span
                          className={`rounded px-2 py-0.5 font-bold uppercase ${
                            activeRun.test_report.passed
                              ? "bg-emerald-500/20 text-emerald-300"
                              : "bg-rose-500/20 text-rose-300"
                          }`}
                        >
                          {activeRun.test_report.passed ? "PASSED" : "FAILED"}
                        </span>
                      </div>
                      <div className="mt-2 font-mono text-slate-300">
                        Total: {activeRun.test_report.total_tests} • Passed:{" "}
                        {activeRun.test_report.passed_tests} • Failed:{" "}
                        {activeRun.test_report.failed_tests}
                      </div>
                    </div>
                  )}

                  <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                    <div className="space-y-2">
                      <h4 className="text-xs font-semibold uppercase text-slate-400">
                        Evidence Artifacts
                      </h4>
                      {artifacts.map((art) => (
                        <button
                          key={art.id}
                          onClick={async () => {
                            const res = await devsquadApi.readArtifact(
                              activeRun.id,
                              art.id
                            );
                            setArtifactPreview({
                              name: res.name,
                              content: res.content,
                            });
                          }}
                          className="w-full rounded-lg border border-slate-800 bg-slate-900/60 p-3 text-left text-xs hover:border-indigo-500"
                        >
                          <div className="font-semibold text-indigo-300">
                            {art.name}
                          </div>
                          <div className="mt-0.5 font-mono text-[11px] text-slate-400">
                            {art.kind} • {art.size_bytes} bytes • sha256:
                            {art.content_sha256.slice(0, 10)}
                          </div>
                        </button>
                      ))}
                    </div>

                    {artifactPreview && (
                      <div className="rounded-lg border border-slate-800 bg-slate-950 p-3 font-mono text-xs">
                        <div className="mb-2 font-semibold text-emerald-300">
                          {artifactPreview.name}
                        </div>
                        <pre className="max-h-80 overflow-auto whitespace-pre-wrap text-[11px] text-slate-300">
                          {artifactPreview.content}
                        </pre>
                      </div>
                    )}
                  </div>
                </div>
              )}
            </>
          )}
        </section>
      </main>
    </div>
  );
}
export default App;

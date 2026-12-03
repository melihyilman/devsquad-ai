import React from "react";
import type { RunDetail } from "../types";

const PIPELINE_STAGES = [
  { key: "product_owner", label: "Product Owner" },
  { key: "architect", label: "Architect + RAG" },
  { key: "supervisor", label: "Supervisor" },
  { key: "backend_dev", label: "Backend Dev" },
  { key: "frontend_dev", label: "Frontend Dev" },
  { key: "qa_engineer", label: "QA + Sandbox" },
  { key: "code_reviewer", label: "Code Reviewer" },
  { key: "devops", label: "DevOps + HITL PR" },
];

export const AgentPipelineBar: React.FC<{ run: RunDetail }> = ({ run }) => {
  const isCompletedStage = (key: string): boolean => {
    if (run.status === "completed") return true;
    if (key === "product_owner") return Boolean(run.requirements);
    if (key === "architect") return Boolean(run.technical_design);
    if (key === "supervisor") return run.tasks.length > 0;
    if (key === "backend_dev")
      return run.tasks.some(
        (t) => t.assigned_role === "backend_dev" && t.status === "completed"
      );
    if (key === "frontend_dev") {
      if (run.technical_design && !run.technical_design.frontend_needed) {
        return false;
      }
      return run.tasks.some(
        (t) => t.assigned_role === "frontend_dev" && t.status === "completed"
      );
    }
    if (key === "qa_engineer") return Boolean(run.test_report?.passed);
    if (key === "code_reviewer")
      return run.review_report?.verdict === "approved";
    if (key === "devops") return Boolean(run.pr_draft);
    return false;
  };

  return (
    <div className="grid grid-cols-2 gap-2 sm:grid-cols-4 lg:grid-cols-8">
      {PIPELINE_STAGES.map((stage) => {
        const active = run.current_agent === stage.key;
        const done = isCompletedStage(stage.key);
        const skipped =
          stage.key === "frontend_dev" &&
          run.technical_design !== null &&
          run.technical_design?.frontend_needed === false;

        return (
          <div
            key={stage.key}
            className={`rounded-lg border px-3 py-2 text-xs transition ${
              active
                ? "border-indigo-400 bg-indigo-500/20 text-indigo-200 shadow-sm shadow-indigo-500/20"
                : done
                ? "border-emerald-500/40 bg-emerald-950/30 text-emerald-300"
                : skipped
                ? "border-slate-800 bg-slate-900/30 text-slate-600"
                : "border-slate-800 bg-slate-900/60 text-slate-400"
            }`}
          >
            <div className="flex items-center justify-between gap-1 font-medium">
              <span className="truncate">{stage.label}</span>
              <span className="text-[10px] uppercase">
                {active ? "LIVE" : done ? "OK" : skipped ? "SKIP" : "•"}
              </span>
            </div>
          </div>
        );
      })}
    </div>
  );
};

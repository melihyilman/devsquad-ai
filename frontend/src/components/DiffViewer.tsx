import React from "react";
import type { ReviewFinding } from "../types";

interface DiffViewerProps {
  diff: string;
  diffSha256: string;
  changedFiles: string[];
  findings?: ReviewFinding[];
}

export const DiffViewer: React.FC<DiffViewerProps> = ({
  diff,
  diffSha256,
  changedFiles,
  findings = [],
}) => {
  const lines = diff ? diff.split("\n") : [];

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-800 bg-slate-900/70 px-4 py-2.5 text-xs">
        <div className="flex items-center gap-2">
          <span className="font-semibold text-slate-300">
            Changed Files ({changedFiles.length})
          </span>
          <div className="flex flex-wrap gap-1.5">
            {changedFiles.map((f) => (
              <span
                key={f}
                className="rounded bg-slate-800 px-2 py-0.5 font-mono text-indigo-300"
              >
                {f}
              </span>
            ))}
          </div>
        </div>
        {diffSha256 && (
          <span className="font-mono text-slate-400">
            SHA-256: <strong className="text-emerald-400">{diffSha256.slice(0, 16)}…</strong>
          </span>
        )}
      </div>

      {findings.length > 0 && (
        <div className="space-y-2 rounded-lg border border-amber-500/30 bg-amber-950/20 p-3">
          <h4 className="text-xs font-semibold uppercase tracking-wider text-amber-300">
            Code Reviewer Findings ({findings.length})
          </h4>
          {findings.map((finding, idx) => (
            <div
              key={`${finding.path}-${idx}`}
              className="rounded border border-slate-800 bg-slate-900/90 p-2.5 text-xs"
            >
              <div className="flex items-center gap-2">
                <span
                  className={`rounded px-1.5 py-0.5 font-semibold uppercase ${
                    finding.severity === "blocking"
                      ? "bg-rose-500/20 text-rose-300"
                      : finding.severity === "warning"
                      ? "bg-amber-500/20 text-amber-300"
                      : "bg-slate-700 text-slate-300"
                  }`}
                >
                  {finding.severity}
                </span>
                <span className="font-mono text-indigo-300">
                  {finding.path}
                  {finding.line ? `:${finding.line}` : ""}
                </span>
                <span className="text-slate-500">[{finding.category}]</span>
              </div>
              <p className="mt-1 text-slate-200">{finding.message}</p>
              <p className="mt-0.5 text-emerald-300/90">
                Fix: {finding.suggested_fix}
              </p>
            </div>
          ))}
        </div>
      )}

      <div className="max-h-[540px] overflow-auto rounded-lg border border-slate-800 bg-slate-950 font-mono text-xs leading-relaxed">
        {lines.length === 0 ? (
          <div className="p-6 text-center text-slate-500">
            No workspace diff changes recorded yet.
          </div>
        ) : (
          lines.map((line, idx) => {
            let cls = "px-4 py-0.5 whitespace-pre text-slate-300";
            if (line.startsWith("+++") || line.startsWith("---")) {
              cls = "px-4 py-0.5 whitespace-pre bg-slate-900 text-slate-400 font-semibold";
            } else if (line.startsWith("@@")) {
              cls = "px-4 py-0.5 whitespace-pre bg-indigo-950/40 text-indigo-300";
            } else if (line.startsWith("+")) {
              cls = "px-4 py-0.5 whitespace-pre bg-emerald-950/35 text-emerald-300";
            } else if (line.startsWith("-")) {
              cls = "px-4 py-0.5 whitespace-pre bg-rose-950/35 text-rose-300";
            } else if (line.startsWith("diff --git")) {
              cls =
                "px-4 py-1 whitespace-pre bg-slate-900 border-t border-slate-800 text-amber-300 font-semibold";
            }
            return (
              <div key={idx} className={cls}>
                {line || " "}
              </div>
            );
          })
        )}
      </div>
    </div>
  );
};

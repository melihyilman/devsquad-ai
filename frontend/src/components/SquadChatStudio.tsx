import React, { useEffect, useState } from "react";
import { FileCode, MessageSquarePlus, Send, Sparkles, Wrench } from "lucide-react";
import { devsquadApi } from "../api/client";
import type { ChatMessageItem, ImprovementProposal } from "../types";

interface SquadChatStudioProps {
  runId: string;
  onRunChanged: () => void;
  onSelectFollowUpRun: (newRunId: string) => void;
}

export const SquadChatStudio: React.FC<SquadChatStudioProps> = ({
  runId,
  onRunChanged,
  onSelectFollowUpRun,
}) => {
  const [messages, setMessages] = useState<ChatMessageItem[]>([]);
  const [input, setInput] = useState("");
  const [mode, setMode] = useState<"auto" | "consult" | "modify">("auto");
  const [sending, setSending] = useState(false);

  const loadMessages = async () => {
    try {
      const list = await devsquadApi.listMessages(runId);
      setMessages(list);
    } catch {
      // ignore transient poll errors
    }
  };

  useEffect(() => {
    void loadMessages();
  }, [runId]);

  const submitMessage = async (text: string, explicitMode = mode) => {
    if (!text.trim() || sending) return;
    setSending(true);
    try {
      const res = await devsquadApi.sendMessage(runId, {
        message: text,
        mode: explicitMode,
      });
      await loadMessages();
      onRunChanged();
      if (res.follow_up_run_id) {
        onSelectFollowUpRun(res.follow_up_run_id);
      }
      setInput("");
    } finally {
      setSending(false);
    }
  };

  const handleImplementProposal = async (proposal: ImprovementProposal) => {
    await submitMessage(proposal.implementation_prompt, "modify");
  };

  return (
    <div className="space-y-4 rounded-xl border border-indigo-500/30 bg-slate-900/70 p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h3 className="flex items-center gap-2 text-sm font-bold text-white">
            <MessageSquarePlus className="h-4 w-4 text-indigo-400" />
            Interactive Squad Studio — UI/UX Review, Brainstorming & Iterative Fixes
          </h3>
          <p className="text-[11px] text-slate-400">
            Ask the squad to critique UI/UX, propose upgrades, or directly modify/fix the codebase across turns.
          </p>
        </div>

        <div className="flex items-center gap-1 rounded-lg border border-slate-800 bg-slate-950 p-1 text-[11px]">
          {(
            [
              ["auto", "Auto Route"],
              ["consult", "UI/UX & Brainstorm"],
              ["modify", "Modify / Fix Code"],
            ] as const
          ).map(([mKey, mLabel]) => (
            <button
              key={mKey}
              type="button"
              onClick={() => setMode(mKey)}
              className={`rounded px-2.5 py-1 font-medium transition ${
                mode === mKey
                  ? "bg-indigo-600 text-white"
                  : "text-slate-400 hover:text-slate-200"
              }`}
            >
              {mLabel}
            </button>
          ))}
        </div>
      </div>

      {/* Quick Prompts */}
      <div className="flex flex-wrap gap-2">
        {[
          [
            "Should we do UI/UX improvements? How can we make this better?",
            "consult",
          ],
          [
            "Review the current implementation for edge cases or visual polish opportunities.",
            "consult",
          ],
          [
            "Add difficulty modes, particle effects, and high-score HUD to the codebase.",
            "modify",
          ],
        ].map(([presetText, presetMode], idx) => (
          <button
            key={idx}
            type="button"
            disabled={sending}
            onClick={() =>
              void submitMessage(
                presetText,
                presetMode as "consult" | "modify"
              )
            }
            className="rounded-full border border-slate-700 bg-slate-950 px-3 py-1 text-[11px] text-slate-300 hover:border-indigo-500 hover:text-indigo-200"
          >
            {presetText}
          </button>
        ))}
      </div>

      {/* Conversation Feed */}
      {messages.length > 0 && (
        <div className="max-h-96 space-y-3 overflow-y-auto rounded-lg border border-slate-800 bg-slate-950/90 p-3 text-xs">
          {messages.map((m) => (
            <div
              key={m.id}
              className={`rounded-lg p-3 ${
                m.role === "user"
                  ? "ml-8 border border-indigo-500/30 bg-indigo-950/30 text-indigo-100"
                  : "mr-4 border border-slate-800 bg-slate-900/90 text-slate-200"
              }`}
            >
              <div className="mb-1 text-[10px] font-bold uppercase tracking-wider text-slate-400">
                {m.role === "user" ? "You" : "DevSquad (UI/UX + Architect + Supervisor)"}
              </div>
              <div className="whitespace-pre-wrap leading-relaxed">{m.content}</div>

              {m.citations && m.citations.length > 0 && (
                <div className="mt-2 flex flex-wrap gap-1.5">
                  {m.citations.map((cit, ci) => (
                    <span
                      key={ci}
                      className="inline-flex items-center gap-1 rounded bg-slate-950 px-2 py-0.5 font-mono text-[10px] text-emerald-300"
                    >
                      <FileCode className="h-3 w-3" />
                      {cit.path}:{cit.line_start}-{cit.line_end}
                    </span>
                  ))}
                </div>
              )}

              {m.proposals && m.proposals.length > 0 && (
                <div className="mt-3 space-y-2 border-t border-slate-800 pt-2.5">
                  <div className="flex items-center gap-1.5 text-[11px] font-semibold text-amber-300">
                    <Sparkles className="h-3.5 w-3.5" />
                    Actionable Improvement Proposals
                  </div>
                  {m.proposals.map((prop) => (
                    <div
                      key={prop.proposal_id}
                      className="rounded-lg border border-slate-700/80 bg-slate-950 p-3"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="font-semibold text-white">
                          {prop.title}
                        </span>
                        <span className="rounded bg-indigo-500/20 px-2 py-0.5 text-[10px] font-bold uppercase text-indigo-300">
                          {prop.category} • {prop.impact} impact
                        </span>
                      </div>
                      <p className="mt-1 text-[11px] text-slate-300">
                        {prop.rationale}
                      </p>
                      <div className="mt-2 flex items-center justify-between gap-2">
                        <span className="font-mono text-[10px] text-slate-500">
                          Files: {prop.affected_files.join(", ")}
                        </span>
                        <button
                          type="button"
                          disabled={sending}
                          onClick={() => void handleImplementProposal(prop)}
                          className="inline-flex items-center gap-1 rounded-md bg-emerald-600 px-3 py-1 text-[11px] font-semibold text-white hover:bg-emerald-500"
                        >
                          <Wrench className="h-3 w-3" />
                          Implement This Upgrade
                        </button>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          ))}
        </div>
      )}

      {/* Input Form */}
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void submitMessage(input);
        }}
        className="flex gap-2"
      >
        <input
          type="text"
          value={input}
          onChange={(e) => setInput(e.target.value)}
          placeholder="Ask 'UI/UX çalışmaları yapmalı mıyız?' or instruct 'Fix bird gravity & add neon HUD'..."
          className="flex-1 rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white placeholder-slate-500 focus:border-indigo-500 focus:outline-none"
        />
        <button
          type="submit"
          disabled={sending}
          className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-500 disabled:opacity-50"
        >
          <Send className="h-3.5 w-3.5" />
          {sending ? "Working..." : "Send to Squad"}
        </button>
      </form>
    </div>
  );
};

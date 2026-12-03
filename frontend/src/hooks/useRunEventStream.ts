import { useEffect, useRef, useState } from "react";
import type { RunStreamEvent } from "../types";

const API_BASE = import.meta.env.VITE_API_BASE_URL || "";

export function useRunEventStream(
  runId: string | null,
  onEventCallback?: () => void
) {
  const [events, setEvents] = useState<RunStreamEvent[]>([]);
  const [connected, setConnected] = useState(false);
  const lastSeqRef = useRef<number>(0);

  useEffect(() => {
    setEvents([]);
    lastSeqRef.current = 0;
    if (!runId || typeof EventSource === "undefined") {
      setConnected(false);
      return;
    }

    const url = `${API_BASE}/api/runs/${runId}/events?after_seq=${lastSeqRef.current}&follow=true`;
    const es = new EventSource(url);

    const handlePayload = (evt: MessageEvent) => {
      try {
        const parsed = JSON.parse(evt.data) as RunStreamEvent;
        if (parsed.sequence_id > lastSeqRef.current) {
          lastSeqRef.current = parsed.sequence_id;
          setEvents((prev) => [...prev, parsed]);
          onEventCallback?.();
        }
      } catch {
        // Ignore non-JSON keepalives
      }
    };

    es.onopen = () => setConnected(true);
    es.onerror = () => setConnected(false);

    const knownTypes = [
      "workspace.prepared",
      "index.completed",
      "agent.started",
      "agent.completed",
      "supervisor.routed",
      "tool.started",
      "tool.completed",
      "tool.denied",
      "tool.failed",
      "qa.completed",
      "review.completed",
      "repair.scheduled",
      "repair.exhausted",
      "run.awaiting_input",
      "run.input_received",
      "run.awaiting_approval",
      "approval.invalidated_by_diff_change",
      "run.completed",
      "run.failed",
      "run.blocked",
      "run.cancelled",
      "chat.user",
      "chat.assistant",
    ];
    for (const t of knownTypes) {
      es.addEventListener(t, handlePayload as EventListener);
    }
    es.onmessage = handlePayload;

    return () => {
      es.close();
      setConnected(false);
    };
  }, [runId]);

  return { events, connected };
}

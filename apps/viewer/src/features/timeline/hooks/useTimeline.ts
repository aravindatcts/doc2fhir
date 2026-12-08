import { useCallback, useEffect, useRef, useState } from "react";
import {
  createSummary,
  fetchPatientTimeline,
  fetchSummary,
  fetchTimeline,
} from "../../../api/client";
import type { SummaryState, TimelineScope } from "../../../components/TimelinePane";
import type { WorkspaceView } from "../../../components/TopBar";
import type { RunResponse, TimelineResponse } from "../../../types/contracts";

function isAbortError(err: unknown): boolean {
  return err instanceof DOMException && err.name === "AbortError";
}

export function useTimeline(openRun: RunResponse | null, view: WorkspaceView, token: string | null) {
  const [timeline, setTimeline] = useState<TimelineResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [selectedEventId, setSelectedEventId] = useState<string | null>(null);
  const [scope, setScope] = useState<TimelineScope>("run");
  const [patientId, setPatientId] = useState<string | null>(null);
  const [summary, setSummary] = useState<SummaryState>({ summary: null, loading: false, error: null });

  const activeRunRef = useRef<string | null>(null);
  const requestSeqRef = useRef(0);
  const abortRef = useRef<AbortController | null>(null);

  const resetForRun = useCallback(() => {
    abortRef.current?.abort();
    abortRef.current = null;
    activeRunRef.current = null;
    setTimeline(null);
    setError(null);
    setSelectedEventId(null);
    setScope("run");
    setPatientId(null);
    setSummary({ summary: null, loading: false, error: null });
  }, []);

  const loadTimeline = useCallback(
    async (runId: string, opts: { refresh?: boolean; patientId?: string | null } = {}) => {
      abortRef.current?.abort();
      const controller = new AbortController();
      abortRef.current = controller;

      activeRunRef.current = runId;
      const req = ++requestSeqRef.current;
      const isCurrent = () => requestSeqRef.current === req && activeRunRef.current === runId;

      setLoading(true);
      setError(null);
      try {
        const data = opts.patientId
          ? await fetchPatientTimeline(opts.patientId, { refresh: opts.refresh, signal: controller.signal, token })
          : await fetchTimeline(runId, { refresh: opts.refresh, signal: controller.signal, token });
        if (isCurrent()) {
          setTimeline(data);
          if (!opts.patientId) setPatientId(data.patient?.id ?? null);
        }
      } catch (err: unknown) {
        if (!isAbortError(err) && isCurrent()) {
          setError(err instanceof Error ? err.message : "Failed to load the timeline");
        }
      } finally {
        if (isCurrent()) setLoading(false);
      }
    },
    [token],
  );

  const loadSummary = useCallback(async (runId: string) => {
    try {
      const found = await fetchSummary(runId, { token });
      if (activeRunRef.current === runId) {
        setSummary((s) => ({ ...s, summary: found, error: null }));
      }
    } catch (err: unknown) {
      if (!isAbortError(err) && activeRunRef.current === runId) {
        setSummary((s) => ({
          ...s,
          error: err instanceof Error ? err.message : "Failed to load the summary",
        }));
      }
    }
  }, [token]);

  const generateSummary = useCallback(async () => {
    if (!openRun) return;
    const runId = openRun.run_id;
    setSummary((s) => ({ ...s, loading: true, error: null }));
    try {
      const made = await createSummary(runId, { token });
      if (activeRunRef.current === runId) {
        setSummary({ summary: made, loading: false, error: null });
      }
    } catch (err: unknown) {
      if (!isAbortError(err) && activeRunRef.current === runId) {
        setSummary((s) => ({
          ...s,
          loading: false,
          error: err instanceof Error ? err.message : "Failed to write the summary",
        }));
      }
    }
  }, [openRun, token]);

  const changeScope = useCallback(
    (next: TimelineScope) => {
      if (!openRun || next === scope) return;
      setScope(next);
      setSelectedEventId(null);
      void loadTimeline(openRun.run_id, { patientId: next === "patient" ? patientId : null });
    },
    [openRun, scope, patientId, loadTimeline],
  );

  const refresh = useCallback(() => {
    if (!openRun) return;
    void loadTimeline(openRun.run_id, {
      refresh: true,
      patientId: scope === "patient" ? patientId : null,
    });
  }, [openRun, scope, patientId, loadTimeline]);

  const openRunId = openRun?.run_id ?? null;
  const openRunStatus = openRun?.status ?? null;
  useEffect(() => {
    if ((view !== "timeline" && view !== "decision") || !openRunId || openRunStatus !== "completed") return;
    if (activeRunRef.current === openRunId) return;
    void loadTimeline(openRunId);
    void loadSummary(openRunId);
  }, [view, openRunId, openRunStatus, loadTimeline, loadSummary]);

  return {
    timeline,
    loading,
    error,
    selectedEventId,
    setSelectedEventId,
    scope,
    patientId,
    summary,
    resetForRun,
    changeScope,
    refresh,
    generateSummary,
  };
}

import { useCallback, useEffect, useRef, useState } from "react";
import type { WorkspaceView } from "../../../components/TopBar";
import type {
  RunResponse,
  SofaApiSource,
  SofaBaselineMode,
  SofaGuideline,
  SofaReport,
} from "../../../types/contracts";
import { fetchPatientSofa, fetchRunSofa } from "../api/sofaApi";

export interface SofaState {
  report: SofaReport | null;
  loading: boolean;
  error: string | null;
  guideline: SofaGuideline;
  source: SofaApiSource;
  baseline: SofaBaselineMode;
  allowSpo2Fallback: boolean;
  assumeRoomAirFio2: boolean;
  setGuideline: (next: SofaGuideline) => void;
  setSource: (next: SofaApiSource) => void;
  setBaseline: (next: SofaBaselineMode) => void;
  setAllowSpo2Fallback: (next: boolean) => void;
  setAssumeRoomAirFio2: (next: boolean) => void;
  refresh: () => void;
}

function isAbortError(err: unknown): boolean {
  return err instanceof DOMException && err.name === "AbortError";
}

export function useSofa(
  openRun: RunResponse | null,
  view: WorkspaceView,
  scope: "run" | "patient",
  patientId: string | null,
  token: string | null,
): SofaState & { resetForRun: () => void } {
  const [report, setReport] = useState<SofaReport | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [guideline, setGuideline] = useState<SofaGuideline>("sofa-1996-sepsis3");
  const [source, setSource] = useState<SofaApiSource>("combined");
  const [baseline, setBaseline] = useState<SofaBaselineMode>("first_day");
  const [allowSpo2Fallback, setAllowSpo2Fallback] = useState(false);
  const [assumeRoomAirFio2, setAssumeRoomAirFio2] = useState(false);

  const requestSeqRef = useRef(0);
  const abortRef = useRef<AbortController | null>(null);
  const lastQueryKeyRef = useRef<string | null>(null);

  const resetForRun = useCallback(() => {
    abortRef.current?.abort();
    abortRef.current = null;
    lastQueryKeyRef.current = null;
    requestSeqRef.current += 1;
    setReport(null);
    setLoading(false);
    setError(null);
  }, []);

  const loadSofa = useCallback(
    async (
      runId: string,
      targetPatientId: string | null,
      opts: {
        guideline: SofaGuideline;
        source: SofaApiSource;
        baseline: SofaBaselineMode;
        allowSpo2Fallback: boolean;
        assumeRoomAirFio2: boolean;
        refresh?: boolean;
      },
    ) => {
      abortRef.current?.abort();
      const controller = new AbortController();
      abortRef.current = controller;

      const req = ++requestSeqRef.current;
      const isCurrent = () => requestSeqRef.current === req;

      setLoading(true);
      setError(null);
      try {
        const query = {
          guideline: opts.guideline,
          source: opts.source,
          baseline: opts.baseline,
          allowSpo2Fallback: opts.allowSpo2Fallback,
          assumeRoomAirFio2: opts.assumeRoomAirFio2,
          refresh: opts.refresh,
          signal: controller.signal,
          token,
        };
        const data = targetPatientId
          ? await fetchPatientSofa(targetPatientId, query)
          : await fetchRunSofa(runId, query);
        if (isCurrent()) {
          setReport(data);
        }
      } catch (err: unknown) {
        if (!isAbortError(err) && isCurrent()) {
          setError(err instanceof Error ? err.message : "Failed to compute SOFA score");
        }
      } finally {
        if (isCurrent()) setLoading(false);
      }
    },
    [token],
  );

  const openRunId = openRun?.run_id ?? null;
  const openRunStatus = openRun?.status ?? null;
  const effectivePatientId = scope === "patient" ? patientId : null;

  useEffect(() => {
    if ((view !== "timeline" && view !== "decision") || !openRunId || openRunStatus !== "completed") return;
    const key = [
      openRunId,
      effectivePatientId ?? "",
      guideline,
      source,
      baseline,
      allowSpo2Fallback ? "1" : "0",
      assumeRoomAirFio2 ? "1" : "0",
    ].join("|");
    if (lastQueryKeyRef.current === key) return;
    lastQueryKeyRef.current = key;
    void loadSofa(openRunId, effectivePatientId, {
      guideline,
      source,
      baseline,
      allowSpo2Fallback,
      assumeRoomAirFio2,
    });
  }, [
    view,
    openRunId,
    openRunStatus,
    effectivePatientId,
    guideline,
    source,
    baseline,
    allowSpo2Fallback,
    assumeRoomAirFio2,
    loadSofa,
  ]);

  useEffect(() => {
    return () => {
      abortRef.current?.abort();
    };
  }, []);

  const refresh = useCallback(() => {
    if (!openRunId || openRunStatus !== "completed") return;
    void loadSofa(openRunId, effectivePatientId, {
      guideline,
      source,
      baseline,
      allowSpo2Fallback,
      assumeRoomAirFio2,
      refresh: true,
    });
  }, [
    openRunId,
    openRunStatus,
    effectivePatientId,
    guideline,
    source,
    baseline,
    allowSpo2Fallback,
    assumeRoomAirFio2,
    loadSofa,
  ]);

  return {
    report,
    loading,
    error,
    guideline,
    source,
    baseline,
    allowSpo2Fallback,
    assumeRoomAirFio2,
    setGuideline,
    setSource,
    setBaseline,
    setAllowSpo2Fallback,
    setAssumeRoomAirFio2,
    refresh,
    resetForRun,
  };
}

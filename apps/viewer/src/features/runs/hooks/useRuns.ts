import { useCallback, useEffect, useState } from "react";
import { fetchRun, listRuns, POLL_INTERVAL_MS, startRun, uploadPdf } from "../../../api/client";
import { ApiError } from "../../../shared/api/http";
import type { RunResponse } from "../../../types/contracts";

function isAbortError(err: unknown): boolean {
  return err instanceof DOMException && err.name === "AbortError";
}

export function useRuns(initialRunId: string | null, token: string | null) {
  const [runs, setRuns] = useState<RunResponse[]>([]);
  const [uploading, setUploading] = useState(false);
  const [openRun, setOpenRun] = useState<RunResponse | null>(null);
  const [errorBanner, setErrorBanner] = useState<string | null>(null);
  const [needsToken, setNeedsToken] = useState(false);

  const refreshRuns = useCallback(async (signal?: AbortSignal) => {
    try {
      const items = await listRuns({ signal, token });
      setRuns(items);
    } catch (err: unknown) {
      if (!isAbortError(err)) {
        if (err instanceof ApiError && err.status === 401) setNeedsToken(true);
        setErrorBanner(err instanceof Error ? err.message : "Failed to load runs");
      }
    }
  }, [token]);

  const openRunById = useCallback(async (runId: string, signal?: AbortSignal): Promise<RunResponse | null> => {
    setErrorBanner(null);
    try {
      const full = await fetchRun(runId, { signal, token });
      setOpenRun(full);
      return full;
    } catch (err: unknown) {
      if (!isAbortError(err)) {
        setErrorBanner(err instanceof Error ? err.message : "Failed to open file");
      }
      return null;
    }
  }, [token]);

  useEffect(() => {
    const controller = new AbortController();
    void refreshRuns(controller.signal);
    if (initialRunId) {
      void openRunById(initialRunId, controller.signal);
    }
    return () => controller.abort();
  }, [initialRunId, refreshRuns, openRunById]);

  // Poll GET /api/runs every 5 seconds while any run on the dashboard is processing.
  const hasRunningJobs = runs.some((r) => r.status === "processing");
  useEffect(() => {
    if (!hasRunningJobs) return;
    const controller = new AbortController();
    const timer = window.setInterval(() => {
      void refreshRuns(controller.signal);
    }, POLL_INTERVAL_MS);
    return () => {
      controller.abort();
      window.clearInterval(timer);
    };
  }, [hasRunningJobs, refreshRuns]);

  // Poll openRun every 5 seconds while the currently open run is processing.
  const openRunId = openRun?.run_id ?? null;
  const openRunStatus = openRun?.status ?? null;
  useEffect(() => {
    if (!openRunId || openRunStatus !== "processing") return;
    const controller = new AbortController();
    const timer = window.setInterval(() => {
      fetchRun(openRunId, { signal: controller.signal, token })
        .then((next) => {
          setOpenRun(next);
          setErrorBanner(null);
        })
        .catch((err: unknown) => {
          if (!isAbortError(err)) {
            setErrorBanner(err instanceof Error ? err.message : "Status polling failed");
          }
        });
    }, POLL_INTERVAL_MS);
    return () => {
      controller.abort();
      window.clearInterval(timer);
    };
  }, [openRunId, openRunStatus, token]);

  const handleUpload = useCallback(async (file: File) => {
    setErrorBanner(null);
    setUploading(true);
    try {
      const created = await uploadPdf(file, { token });
      setRuns((prev) => [created, ...prev.filter((r) => r.run_id !== created.run_id)]);
    } catch (err: unknown) {
      setErrorBanner(err instanceof Error ? err.message : "Upload failed");
    } finally {
      setUploading(false);
    }
  }, [token]);

  const handleStartExtraction = useCallback(async (runId: string) => {
    setErrorBanner(null);
    try {
      const started = await startRun(runId, { token });
      setRuns((prev) => prev.map((r) => (r.run_id === runId ? started : r)));
    } catch (err: unknown) {
      setErrorBanner(err instanceof Error ? err.message : "Failed to start extraction");
    }
  }, [token]);

  const closeRun = useCallback(() => {
    setOpenRun(null);
    void refreshRuns();
  }, [refreshRuns]);

  return {
    runs,
    uploading,
    openRun,
    errorBanner,
    needsToken,
    refreshRuns,
    openRunById,
    handleUpload,
    handleStartExtraction,
    closeRun,
  };
}

import type { RunResponse, TimelineResponse } from "../types/contracts";

export const POLL_INTERVAL_MS = 5000;

export async function listRuns(): Promise<RunResponse[]> {
  const res = await fetch("/api/runs");
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(String(err.detail ?? `Failed to list runs (${res.status})`));
  }
  const data = (await res.json()) as { runs: RunResponse[] };
  return data.runs ?? [];
}

export async function uploadPdf(file: File): Promise<RunResponse> {
  const form = new FormData();
  form.append("file", file);
  const res = await fetch("/api/runs", { method: "POST", body: form });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(String(err.detail ?? `Upload failed (${res.status})`));
  }
  return (await res.json()) as RunResponse;
}

export async function startRun(runId: string): Promise<RunResponse> {
  const res = await fetch(`/api/runs/${encodeURIComponent(runId)}/start`, { method: "POST" });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(String(err.detail ?? `Failed to start extraction (${res.status})`));
  }
  return (await res.json()) as RunResponse;
}

export async function fetchRun(runId: string): Promise<RunResponse> {
  const res = await fetch(`/api/runs/${encodeURIComponent(runId)}`);
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(String(err.detail ?? `Status check failed (${res.status})`));
  }
  return (await res.json()) as RunResponse;
}

/** Patient timeline for a completed run (409 while the run is not completed). */
export async function fetchTimeline(runId: string): Promise<TimelineResponse> {
  const res = await fetch(`/api/runs/${encodeURIComponent(runId)}/timeline`);
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(String(err.detail ?? `Timeline request failed (${res.status})`));
  }
  return (await res.json()) as TimelineResponse;
}

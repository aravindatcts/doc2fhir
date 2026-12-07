import type { ClinicalSummary, RunResponse, TimelineResponse } from "../types/contracts";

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

async function getJson<T>(url: string, init: RequestInit | undefined, what: string): Promise<T> {
  const res = await fetch(url, init);
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(String(err.detail ?? `${what} failed (${res.status})`));
  }
  return (await res.json()) as T;
}

/** Patient timeline for a completed run (409 while the run is not completed). refresh: re-read the FHIR server. */
export async function fetchTimeline(
  runId: string,
  opts: { refresh?: boolean } = {},
): Promise<TimelineResponse> {
  const q = opts.refresh ? "?refresh=true" : "";
  return getJson(`/api/runs/${encodeURIComponent(runId)}/timeline${q}`, undefined, "Timeline request");
}

/** One timeline across all completed runs for the patient (each document once, its latest run). */
export async function fetchPatientTimeline(
  patientId: string,
  opts: { refresh?: boolean } = {},
): Promise<TimelineResponse> {
  const q = opts.refresh ? "?refresh=true" : "";
  return getJson(
    `/api/patients/${encodeURIComponent(patientId)}/timeline${q}`,
    undefined,
    "Patient timeline request",
  );
}

/** The stored clinical-course summary, or null when none has been written yet. */
export async function fetchSummary(runId: string): Promise<ClinicalSummary | null> {
  const res = await fetch(`/api/runs/${encodeURIComponent(runId)}/summary`);
  if (res.status === 404) return null;
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(String(err.detail ?? `Summary request failed (${res.status})`));
  }
  return (await res.json()) as ClinicalSummary;
}

/** Ask the summary model to write the clinical course; every sentence is checked on the server. */
export async function createSummary(runId: string): Promise<ClinicalSummary> {
  return getJson(
    `/api/runs/${encodeURIComponent(runId)}/summary`,
    { method: "POST" },
    "Summary",
  );
}

import { requestJson, requestJsonOrNull } from "../shared/api/http";
import {
  parseClinicalSummary,
  parseRunListResponse,
  parseRunResponse,
  parseTimelineResponse,
} from "../shared/api/validators";
import type { ClinicalSummary, RunResponse, TimelineResponse } from "../types/contracts";

export const POLL_INTERVAL_MS = 5000;

export interface RequestOptions {
  signal?: AbortSignal;
  token?: string | null;
}

export async function listRuns(opts: RequestOptions = {}): Promise<RunResponse[]> {
  return requestJson("/api/runs", { signal: opts.signal }, parseRunListResponse, "List runs", opts.token);
}

export async function uploadPdf(file: File, opts: RequestOptions = {}): Promise<RunResponse> {
  const form = new FormData();
  form.append("file", file);
  return requestJson("/api/runs", { method: "POST", body: form, signal: opts.signal }, parseRunResponse, "Upload", opts.token);
}

export async function startRun(runId: string, opts: RequestOptions = {}): Promise<RunResponse> {
  return requestJson(
    `/api/runs/${encodeURIComponent(runId)}/start`,
    { method: "POST", signal: opts.signal },
    parseRunResponse,
    "Start extraction",
    opts.token,
  );
}

export async function fetchRun(runId: string, opts: RequestOptions = {}): Promise<RunResponse> {
  return requestJson(
    `/api/runs/${encodeURIComponent(runId)}`,
    { signal: opts.signal },
    parseRunResponse,
    "Status check",
    opts.token,
  );
}

/** Patient timeline for a completed run (409 while the run is not completed). refresh: re-read the FHIR server. */
export async function fetchTimeline(
  runId: string,
  opts: RequestOptions & { refresh?: boolean } = {},
): Promise<TimelineResponse> {
  const q = opts.refresh ? "?refresh=true" : "";
  return requestJson(
    `/api/runs/${encodeURIComponent(runId)}/timeline${q}`,
    { signal: opts.signal },
    parseTimelineResponse,
    "Timeline request",
    opts.token,
  );
}

/** One timeline across all completed runs for the patient (each document once, its latest run). */
export async function fetchPatientTimeline(
  patientId: string,
  opts: RequestOptions & { refresh?: boolean } = {},
): Promise<TimelineResponse> {
  const q = opts.refresh ? "?refresh=true" : "";
  return requestJson(
    `/api/patients/${encodeURIComponent(patientId)}/timeline${q}`,
    { signal: opts.signal },
    parseTimelineResponse,
    "Patient timeline request",
    opts.token,
  );
}

/** The stored clinical-course summary, or null when none has been written yet. */
export async function fetchSummary(
  runId: string,
  opts: RequestOptions = {},
): Promise<ClinicalSummary | null> {
  return requestJsonOrNull(
    `/api/runs/${encodeURIComponent(runId)}/summary`,
    { signal: opts.signal },
    parseClinicalSummary,
    "Summary request",
    opts.token,
  );
}

/** Ask the summary model to write the clinical course; every sentence is checked on the server. */
export async function createSummary(
  runId: string,
  opts: RequestOptions = {},
): Promise<ClinicalSummary> {
  return requestJson(
    `/api/runs/${encodeURIComponent(runId)}/summary`,
    { method: "POST", signal: opts.signal },
    parseClinicalSummary,
    "Summary",
    opts.token,
  );
}

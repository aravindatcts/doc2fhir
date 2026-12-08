import { requestJson } from "../../../shared/api/http";
import { parseSofaReport } from "../../../shared/api/validators";
import type {
  SofaApiSource,
  SofaBaselineMode,
  SofaGuideline,
  SofaReport,
} from "../../../types/contracts";

export interface SofaQueryOptions {
  guideline?: SofaGuideline;
  source?: SofaApiSource;
  baseline?: SofaBaselineMode;
  allowSpo2Fallback?: boolean;
  assumeRoomAirFio2?: boolean;
  refresh?: boolean;
  signal?: AbortSignal;
  token?: string | null;
}

function buildSofaQuery(opts: SofaQueryOptions): string {
  const params = new URLSearchParams();
  if (opts.guideline) params.set("guideline", opts.guideline);
  if (opts.source) params.set("source", opts.source);
  if (opts.baseline) params.set("baseline", opts.baseline);
  if (opts.allowSpo2Fallback) params.set("allow_spo2_fallback", "true");
  if (opts.assumeRoomAirFio2) params.set("assume_room_air_fio2", "true");
  if (opts.refresh) params.set("refresh", "true");
  const qs = params.toString();
  return qs ? `?${qs}` : "";
}

export function fetchRunSofa(runId: string, opts: SofaQueryOptions = {}): Promise<SofaReport> {
  const url = `/api/runs/${encodeURIComponent(runId)}/sofa${buildSofaQuery(opts)}`;
  return requestJson(url, { signal: opts.signal }, parseSofaReport, "SOFA fetch", opts.token);
}

export function fetchPatientSofa(patientId: string, opts: SofaQueryOptions = {}): Promise<SofaReport> {
  const url = `/api/patients/${encodeURIComponent(patientId)}/sofa${buildSofaQuery(opts)}`;
  return requestJson(url, { signal: opts.signal }, parseSofaReport, "Patient SOFA fetch", opts.token);
}

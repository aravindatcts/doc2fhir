import type {
  ClinicalSummary,
  RunResponse,
  RunStatus,
  SummaryStatus,
  TimelineResponse,
} from "../../types/contracts";

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

const RUN_STATUSES: ReadonlySet<string> = new Set<RunStatus>([
  "uploaded",
  "processing",
  "completed",
  "failed",
]);

const SUMMARY_STATUSES: ReadonlySet<string> = new Set<SummaryStatus>([
  "ok",
  "no_grounded_sentences",
  "model_error",
  "model_output_not_parsed",
  "no_events",
]);

export function parseRunResponse(value: unknown): RunResponse {
  if (!isRecord(value)) {
    throw new Error("Invalid run payload: expected JSON object.");
  }
  const { run_id, filename, status, message, pdf_url } = value;
  if (
    typeof run_id !== "string" ||
    typeof filename !== "string" ||
    typeof status !== "string" ||
    !RUN_STATUSES.has(status) ||
    typeof message !== "string" ||
    typeof pdf_url !== "string"
  ) {
    throw new Error("Invalid run payload: missing required fields.");
  }
  return value as unknown as RunResponse;
}

export function parseRunListResponse(value: unknown): RunResponse[] {
  if (!isRecord(value) || !Array.isArray(value.runs)) {
    throw new Error("Invalid runs list payload: expected { runs: [...] }.");
  }
  return value.runs.map(parseRunResponse);
}

export function parseTimelineResponse(value: unknown): TimelineResponse {
  if (
    !isRecord(value) ||
    typeof value.run_id !== "string" ||
    !isRecord(value.sources) ||
    !isRecord(value.range) ||
    !Array.isArray(value.days) ||
    !Array.isArray(value.series) ||
    !Array.isArray(value.undated) ||
    !Array.isArray(value.superseded) ||
    !Array.isArray(value.issues)
  ) {
    throw new Error("Invalid timeline payload from server.");
  }
  return value as unknown as TimelineResponse;
}

export function parseClinicalSummary(value: unknown): ClinicalSummary {
  if (
    !isRecord(value) ||
    typeof value.run_id !== "string" ||
    typeof value.status !== "string" ||
    !SUMMARY_STATUSES.has(value.status) ||
    typeof value.generated_at !== "string" ||
    !Array.isArray(value.sentences)
  ) {
    throw new Error("Invalid clinical summary payload from server.");
  }
  return value as unknown as ClinicalSummary;
}

/** TypeScript contracts mirroring doc2fhir findings.json, bundle.json, and viewer API responses. */

export interface BBox {
  x0: number;
  y0: number;
  x1: number;
  y1: number;
}

export interface Citation {
  document_id: string;
  page: number;
  char_start: number;
  char_end: number;
  quote: string;
  bboxes: BBox[];
  channel: "rules" | "llm";
  grounding_status: "exact" | "normalized" | "fuzzy" | "not_found";
  grounding_score: number;
}

export interface Coding {
  system: string;
  code: string;
  display?: string | null;
}

export interface Finding {
  finding_id: string;
  kind: "lab" | "vital" | "diagnosis" | "medication" | "procedure" | "encounter";
  label: string;
  code?: Coding | null;
  value?: number | null;
  value_text?: string | null;
  unit?: string | null;
  unit_ucum?: string | null;
  effective_time?: string | null;
  polarity: "affirmed" | "negated";
  experiencer: "patient" | "family" | "other";
  certainty: "certain" | "suspected" | "hypothetical";
  citations: Citation[];
  reconciliation_status: string;
  status: "accepted" | "needs_review" | "rejected";
  status_reason?: string | null;
  attributes: Record<string, string>;
}

export interface Issue {
  severity: "error" | "warning" | "info";
  stage: string;
  code: string;
  message: string;
  finding_id?: string | null;
  page?: number | null;
}

export interface SourceDocument {
  document_id: string;
  filename: string;
  media_type: string;
  page_count: number;
  size_bytes: number;
}

export interface PatientContext {
  mrn?: string | null;
  name?: string | null;
  birth_date?: string | null;
  citations: Citation[];
}

export interface FindingsDocument {
  schema_version: string;
  extracted_at: string;
  source: SourceDocument;
  patient?: PatientContext | null;
  findings: Finding[];
  issues: Issue[];
}

export interface FhirTag {
  system?: string;
  code?: string;
  display?: string;
}

export interface FhirExtension {
  url: string;
  valueString?: string;
  valuePositiveInt?: number;
  valueInteger?: number;
  valueDecimal?: number;
  extension?: FhirExtension[];
}

export interface FhirResource {
  resourceType: string;
  id?: string;
  meta?: {
    source?: string;
    tag?: FhirTag[];
  };
  extension?: FhirExtension[];
  identifier?: Array<{ system?: string; value?: string }>;
  target?: Array<{ reference?: string }>;
  [key: string]: unknown;
}

export interface FhirBundle {
  resourceType: "Bundle";
  type: string;
  entry?: Array<{
    fullUrl?: string;
    resource?: FhirResource;
  }>;
}

export type RunStatus = "uploaded" | "processing" | "completed" | "failed";

export interface RunResponse {
  run_id: string;
  filename: string;
  status: RunStatus;
  message: string;
  pdf_url: string;
  error?: string | null;
  page_count?: number | null;
  findings_count?: number | null;
  created_at?: string;
  updated_at?: string;
  findings?: FindingsDocument | null;
  bundle?: FhirBundle | null;
  conversion_report?: Record<string, unknown> | null;
}

// --- patient timeline (GET /api/runs/{run_id}/timeline) -------------------------------------------

export type TimePrecision = "year" | "month" | "date" | "local_datetime" | "datetime";
export type TimelineCategory =
  | "lab"
  | "vital"
  | "observation"
  | "condition"
  | "encounter"
  | "procedure"
  | "medication"
  | "report"
  | "immunization"
  | "allergy"
  | "other";
export type TimelineSource = "run" | "fhir_server";
export type FhirServerStatus = "ok" | "disabled" | "not_queried" | "patient_not_on_server" | "unavailable";

export interface TimelineCitation {
  document_id: string | null;
  page: number | null;
  char_start: number | null;
  char_end: number | null;
  quote: string | null;
  channel: string | null;
  grounding_status: string | null;
  bboxes: number[][];
}

export interface ReferenceRange {
  low: number | null;
  high: number | null;
  unit: string | null;
  text: string | null; // as printed ("Ref 0.5-2.2")
}

/** high/low/abnormal. basis "printed": the report prints the flag; "range": outside the printed range (computed). */
export type TimelineFlag = "high" | "low" | "abnormal";
export type FlagBasis = "printed" | "range";

export interface TimelineEvent {
  id: string; // "Observation/d2f-…"
  resource_type: string;
  category: TimelineCategory;
  label: string;
  code: { system: string | null; code: string | null; display: string | null } | null;
  value: number | string | null;
  unit: string | null;
  unit_code?: string | null;
  status: string | null;
  interpretation?: string | null; // printed flag as written (H, L, HH…)
  reference_range?: ReferenceRange | null;
  flag?: TimelineFlag | null;
  flag_basis?: FlagBasis | null;
  time: string | null; // as written; see time_precision
  end: string | null;
  time_precision: TimePrecision | null;
  time_field: string | null;
  time_source: string | null;
  sources: TimelineSource[];
  finding_id: string | null;
  citations: TimelineCitation[];
  cited: boolean; // false: from the FHIR server without a page citation
}

export interface UndatedTimelineEvent extends TimelineEvent {
  reason: string;
}

/** On the FHIR server, citing this run's document, but not in the run: an earlier extraction of the same PDF. */
export interface SupersededTimelineEvent extends TimelineEvent {
  reason: string;
}

/** A finding held back for review (needs_review): not FHIR, listed with its reason. */
export interface ReviewTimelineEvent extends TimelineEvent {
  reason: string;
}

export interface TimelineDay {
  date: string; // YYYY-MM-DD, or YYYY-MM / YYYY when the source gives no finer date
  precision: "year" | "month" | "date";
  events: TimelineEvent[];
}

export interface SeriesPoint {
  time: string;
  time_precision: TimePrecision;
  value: number;
  event_id: string;
  flag?: TimelineFlag | null;
  flag_basis?: FlagBasis | null;
  /** set when the value was converted into the series unit */
  original_value?: number | null;
  original_unit?: string | null;
}

export interface TimelineSeries {
  key: string; // "system|code"
  label: string;
  unit: string | null;
  points: SeriesPoint[];
  reference_range?: ReferenceRange | null;
  converted_from?: string[];
}

export interface TimelineSpan {
  key: string;
  kind: "condition" | "medication" | "location" | "review";
  label: string;
  code: { system: string | null; code: string | null; display: string | null } | null;
  status: string | null;
  start: string;
  start_precision: TimePrecision;
  end: string | null;
  end_precision: TimePrecision | null;
  /** true only when the source states the end (a location stay); mention spans end at the last mention */
  end_stated: boolean;
  basis: "mentions" | "stated_period" | "marks"; // marks: points only, no bar (review items)
  count: number;
  marks: { time: string; time_precision: TimePrecision; event_id: string }[];
  pages: number[];
}

export interface TimelineIssue {
  code: string;
  message: string;
  resource: string | null;
}

export interface TimelineResponse {
  run_id: string;
  patient: { id: string; mrn: string | null; name: string | null; birth_date: string | null } | null;
  sources: {
    run: { resources: number };
    fhir_server: {
      status: FhirServerStatus;
      base_url: string | null;
      resources: number;
      truncated: boolean;
      error: string | null;
      fetched_at?: string | null;
      cached?: boolean;
    };
  };
  range: { start: string | null; end: string | null };
  days: TimelineDay[];
  series: TimelineSeries[];
  undated: UndatedTimelineEvent[];
  superseded: SupersededTimelineEvent[];
  review?: ReviewTimelineEvent[];
  spans: TimelineSpan[];
  issues: TimelineIssue[];
  runs?: RunRef[];
}

export interface RunRef {
  run_id: string;
  filename: string | null;
  document_id: string | null;
  created_at: string | null;
}

// --- clinical-course summary (GET/POST /api/runs/{run_id}/summary; decision 0008) ------------------------

export type SummaryStatus =
  | "ok"
  | "no_grounded_sentences"
  | "model_error"
  | "model_output_not_parsed"
  | "no_events";

export interface SummarySentence {
  text: string;
  event_ids: string[];
  accepted: boolean;
  reasons: string[];
}

export interface ClinicalSummary {
  run_id: string;
  status: SummaryStatus;
  model: string | null;
  generated_at: string;
  sentences: SummarySentence[];
  accepted: number;
  rejected: number;
  events_in_prompt: number;
  error: string | null;
  notice: string;
}

// --- deterministic daily SOFA scoring (GET /api/runs/{run_id}/sofa, /api/patients/{patient_id}/sofa) ---

export type SofaGuideline = "sofa-1996-sepsis3" | "sofa-2-2025";
export type SofaBaselineMode = "first_day" | "zero";
export type SofaDataSource = "combined" | "server" | "bundle";
export type SofaApiSource = "combined" | "server";
export type SofaOrganSystem =
  | "respiration"
  | "coagulation"
  | "liver"
  | "cardiovascular"
  | "cns"
  | "renal";
export type SofaOrganStatus = "measured" | "missing" | "insufficient_data";
export type SofaIssueSeverity = "info" | "warning" | "error";
export type SofaEvidenceSource = "run" | "fhir_server" | "bundle";

export const SOFA_ORGAN_ORDER: readonly SofaOrganSystem[] = [
  "respiration",
  "coagulation",
  "liver",
  "cardiovascular",
  "cns",
  "renal",
] as const;

export interface SofaCitation {
  document_id: string | null;
  page: number | null;
  quote: string | null;
  bboxes: number[][];
}

export interface SofaEvidence {
  resource_id: string;
  resource_type: string;
  metric: string;
  value: number | string | null;
  unit: string | null;
  normalized_value: number | null;
  normalized_unit: string | null;
  timestamp: string | null;
  source: SofaEvidenceSource;
  finding_id: string | null;
  derived: boolean;
  citations: SofaCitation[];
}

export interface SofaIssue {
  severity: SofaIssueSeverity;
  code: string;
  message: string;
  date: string | null;
  organ: SofaOrganSystem | null;
  resource: string | null;
}

export interface OrganScore {
  organ: SofaOrganSystem;
  display_name: string;
  score: number | null;
  status: SofaOrganStatus;
  capped_no_resp_support: boolean;
  note: string | null;
  evidence: SofaEvidence[];
}

export interface DailySofa {
  date: string;
  total_score: number;
  min_possible_total: number;
  max_possible_total: number;
  measured_domains: number;
  missing_domains: SofaOrganSystem[];
  delta_from_baseline: number | null;
  sepsis3_alert: boolean;
  partial_data: boolean;
  organs: Record<SofaOrganSystem, OrganScore>;
}

export interface SofaPatient {
  id: string;
  mrn: string | null;
  name: string | null;
  birth_date: string | null;
}

export interface SofaServerSource {
  status: FhirServerStatus;
  base_url: string | null;
  resources: number;
  truncated: boolean;
  error: string | null;
  fetched_at: string | null;
}

export interface SofaReport {
  schema_version: string;
  guideline: SofaGuideline;
  baseline_mode: SofaBaselineMode;
  baseline_score: number | null;
  source_mode: SofaDataSource;
  allow_spo2_fallback: boolean;
  assume_room_air_fio2: boolean;
  computed_at: string;
  patient: SofaPatient | null;
  fhir_server: SofaServerSource;
  days: DailySofa[];
  max_total_score: number | null;
  any_sepsis3_alert: boolean;
  issues: SofaIssue[];
  notice: string;
}

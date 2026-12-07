import type { TimelineCitation, TimelineEvent, TimelineResponse } from "../types/contracts";

export const DOC = "0".repeat(64);

function cite(page: number, quote: string, documentId = DOC): TimelineCitation {
  return {
    document_id: documentId,
    page,
    char_start: 0,
    char_end: quote.length,
    quote,
    channel: "rules",
    grounding_status: "exact",
    bboxes: [[0.1, 0.2, 0.3, 0.24]],
  };
}

function ev(partial: Partial<TimelineEvent> & Pick<TimelineEvent, "id" | "label">): TimelineEvent {
  return {
    resource_type: partial.id.split("/")[0],
    category: "lab",
    code: null,
    value: null,
    unit: null,
    status: "final",
    time: null,
    end: null,
    time_precision: null,
    time_field: null,
    time_source: null,
    sources: ["run"],
    finding_id: null,
    citations: [],
    cited: false,
    ...partial,
  };
}

const LOINC_LACTATE = { system: "http://loinc.org", code: "2524-7", display: "Lactate" };

export const LACTATE_1 = ev({
  id: "Observation/d2f-f1",
  label: "Lactate",
  code: LOINC_LACTATE,
  value: 4.2,
  unit: "mmol/L",
  time: "2026-11-09T22:15",
  time_precision: "local_datetime",
  time_field: "stated-effective-time",
  time_source: "note",
  finding_id: "f1",
  citations: [cite(1, "Lactate 4.2 mmol/L")],
  cited: true,
});

export const TEMP = ev({
  id: "Observation/d2f-t1",
  label: "Body temperature",
  category: "vital",
  value: 101.2,
  unit: "F",
  time: "2026-11-09T21:00:00-08:00",
  time_precision: "datetime",
  time_field: "effectiveDateTime",
  finding_id: "t1",
  citations: [cite(2, "Temp 101.2 F")],
  cited: true,
});

export const LACTATE_2 = ev({
  id: "Observation/d2f-f2",
  label: "Lactate",
  code: LOINC_LACTATE,
  value: 2.1,
  unit: "mmol/L",
  time: "2026-11-10",
  time_precision: "date",
  time_field: "effectiveDateTime",
  finding_id: "f2",
  citations: [cite(2, "Lactate 2.1")],
  cited: true,
  sources: ["run", "fhir_server"],
});

export const ENCOUNTER = ev({
  id: "Encounter/enc1",
  label: "Encounter (inpatient encounter)",
  category: "encounter",
  status: "finished",
  time: "2026-11-09T18:00:00Z",
  end: "2026-11-12T10:00:00Z",
  time_precision: "datetime",
  time_field: "period.start",
  sources: ["fhir_server"],
});

export const SEPSIS = {
  ...ev({
    id: "Condition/d2f-dx1",
    label: "Sepsis",
    category: "condition",
    status: "confirmed/active",
    finding_id: "dx1",
    citations: [cite(1, "Sepsis")],
    cited: true,
  }),
  reason: "no_time_in_source",
};

export const STALE_SPO2 = {
  ...ev({
    id: "Observation/d2f-old",
    label: "SpO2",
    category: "vital",
    value: 9,
    unit: "%",
    time: "2026-11-09T08:30",
    time_precision: "local_datetime",
    sources: ["fhir_server"],
    citations: [cite(2, "SpO2 9")],
    cited: true,
  }),
  reason: "same_document_not_in_this_run",
};

export const TIMELINE: TimelineResponse = {
  run_id: "run-123",
  patient: { id: "d2f-pat-1", mrn: "SYN-000456", name: "Testpatient, Charlie", birth_date: "1957-02-11" },
  sources: {
    run: { resources: 6 },
    fhir_server: {
      status: "ok",
      base_url: "http://localhost:8080/fhir",
      resources: 3,
      truncated: false,
      error: null,
    },
  },
  range: { start: "2026-11-09T18:00:00Z", end: "2026-11-12T10:00:00" },
  days: [
    { date: "2026-11-09", precision: "date", events: [ENCOUNTER, TEMP, LACTATE_1] },
    { date: "2026-11-10", precision: "date", events: [LACTATE_2] },
  ],
  series: [
    {
      key: "http://loinc.org|2524-7",
      label: "Lactate",
      unit: "mmol/L",
      points: [
        { time: LACTATE_1.time!, time_precision: "local_datetime", value: 4.2, event_id: LACTATE_1.id },
        { time: LACTATE_2.time!, time_precision: "date", value: 2.1, event_id: LACTATE_2.id },
      ],
    },
  ],
  undated: [SEPSIS],
  superseded: [STALE_SPO2],
  spans: [
    {
      key: "location:ed",
      kind: "location",
      label: "Emergency Department",
      code: null,
      status: null,
      start: ENCOUNTER.time!,
      start_precision: "datetime",
      end: null,
      end_precision: null,
      end_stated: false,
      basis: "stated_period",
      count: 1,
      marks: [{ time: ENCOUNTER.time!, time_precision: "datetime", event_id: ENCOUNTER.id }],
      pages: [],
    },
    {
      key: "medication:rxnorm|7512",
      kind: "medication",
      label: "Norepinephrine",
      code: null,
      status: null,
      start: LACTATE_1.time!,
      start_precision: "local_datetime",
      end: LACTATE_1.time,
      end_precision: "local_datetime",
      end_stated: false,
      basis: "mentions",
      count: 1,
      marks: [{ time: LACTATE_1.time!, time_precision: "local_datetime", event_id: LACTATE_1.id }],
      pages: [1],
    },
    {
      key: "condition:hyperlactatemia",
      kind: "condition",
      label: "Hyperlactatemia",
      code: null,
      status: "confirmed/active",
      start: LACTATE_1.time!,
      start_precision: "local_datetime",
      end: LACTATE_2.time,
      end_precision: "date",
      end_stated: false,
      basis: "mentions",
      count: 3,
      marks: [
        { time: LACTATE_1.time!, time_precision: "local_datetime", event_id: LACTATE_1.id },
        { time: LACTATE_2.time!, time_precision: "date", event_id: LACTATE_2.id },
      ],
      pages: [1, 2],
    },
  ],
  issues: [
    {
      code: "superseded_server_resources",
      message: "1 resources on the FHIR server cite this run's document but are not in this run.",
      resource: null,
    },
  ],
};

import { describe, expect, it } from "vitest";
import {
  fhirResourcesForFinding,
  findFindingsForSelectedText,
  highlightsForFinding,
} from "../lib/highlighting";
import type { FhirBundle, Finding } from "../types/contracts";

const SAMPLE_FINDING: Finding = {
  finding_id: "abc123",
  kind: "lab",
  label: "Lactate",
  code: { system: "http://loinc.org", code: "2524-7", display: "Lactate" },
  value: 4.2,
  value_text: "4.2",
  unit: "mmol/L",
  unit_ucum: "mmol/L",
  effective_time: "2026-11-09T05:55:00",
  polarity: "affirmed",
  experiencer: "patient",
  certainty: "certain",
  citations: [
    {
      document_id: "0".repeat(64),
      page: 2,
      char_start: 10,
      char_end: 28,
      quote: "Lactate 4.2 mmol/L",
      bboxes: [{ x0: 0.1, y0: 0.2, x1: 0.3, y1: 0.23 }],
      channel: "rules",
      grounding_status: "exact",
      grounding_score: 1.0,
    },
  ],
  reconciliation_status: "confirmed_both",
  status: "accepted",
  attributes: {},
};

const SAMPLE_BUNDLE: FhirBundle = {
  resourceType: "Bundle",
  type: "transaction",
  entry: [
    {
      resource: {
        resourceType: "Observation",
        id: "d2f-abc123",
        meta: { source: "urn:doc2fhir:document:000:page:2:chars:10-28" },
      },
    },
    {
      resource: {
        resourceType: "Provenance",
        id: "d2f-prov-abc123",
        target: [{ reference: "Observation/d2f-abc123" }],
      },
    },
  ],
};

describe("highlighting helpers", () => {
  it("maps finding citations to normalized PDF highlights", () => {
    const hs = highlightsForFinding(SAMPLE_FINDING);
    expect(hs).toEqual([
      {
        page: 2,
        x0: 0.1,
        y0: 0.2,
        x1: 0.3,
        y1: 0.23,
        kind: "selected",
        findingId: "abc123",
      },
    ]);
  });

  it("matches selected text in extracted pane back to findings", () => {
    const hits = findFindingsForSelectedText("4.2 mmol/L", [SAMPLE_FINDING], 2);
    expect(hits.map((f) => f.finding_id)).toEqual(["abc123"]);
  });

  it("resolves linked FHIR primary resource and Provenance by finding_id", () => {
    const resources = fhirResourcesForFinding("abc123", SAMPLE_BUNDLE);
    expect(resources.map((r) => `${r.resourceType}/${r.id}`)).toEqual([
      "Observation/d2f-abc123",
      "Provenance/d2f-prov-abc123",
    ]);
  });
});

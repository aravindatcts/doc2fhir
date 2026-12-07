import { describe, expect, it } from "vitest";
import { buildFhirGraph, defaultGraphScope } from "../lib/fhirGraph";
import type { FhirBundle, Finding } from "../types/contracts";

const SAMPLE_FINDINGS: Finding[] = [
  {
    finding_id: "f1",
    kind: "lab",
    label: "Lactate",
    value: 4.2,
    value_text: "4.2",
    unit: "mmol/L",
    polarity: "affirmed",
    experiencer: "patient",
    certainty: "certain",
    citations: [
      {
        document_id: "0".repeat(64),
        page: 1,
        char_start: 0,
        char_end: 18,
        quote: "Lactate 4.2 mmol/L",
        bboxes: [{ x0: 0.1, y0: 0.2, x1: 0.3, y1: 0.22 }],
        channel: "rules",
        grounding_status: "exact",
        grounding_score: 1.0,
      },
    ],
    reconciliation_status: "confirmed_both",
    status: "accepted",
    attributes: {},
  },
  {
    finding_id: "f2",
    kind: "diagnosis",
    label: "Sepsis",
    polarity: "affirmed",
    experiencer: "patient",
    certainty: "certain",
    citations: [
      {
        document_id: "0".repeat(64),
        page: 2,
        char_start: 0,
        char_end: 6,
        quote: "Sepsis",
        bboxes: [{ x0: 0.1, y0: 0.4, x1: 0.2, y1: 0.42 }],
        channel: "llm",
        grounding_status: "exact",
        grounding_score: 1.0,
      },
    ],
    reconciliation_status: "confirmed_both",
    status: "accepted",
    attributes: {},
  },
];

const SAMPLE_BUNDLE: FhirBundle = {
  resourceType: "Bundle",
  type: "transaction",
  entry: [
    { resource: { resourceType: "Patient", id: "d2f-patient-1", name: [{ text: "Testpatient, Charlie" }] } },
    {
      resource: {
        resourceType: "DocumentReference",
        id: "d2f-doc-1",
        subject: { reference: "Patient/d2f-patient-1" },
        description: "chart.pdf",
      },
    },
    {
      resource: {
        resourceType: "Observation",
        id: "d2f-f1",
        subject: { reference: "Patient/d2f-patient-1" },
        derivedFrom: [{ reference: "DocumentReference/d2f-doc-1" }],
      },
    },
    {
      resource: {
        resourceType: "Condition",
        id: "d2f-f2",
        subject: { reference: "Patient/d2f-patient-1" },
        evidence: [{ detail: [{ reference: "DocumentReference/d2f-doc-1" }] }],
      },
    },
    {
      resource: {
        resourceType: "Provenance",
        id: "d2f-prov-f1",
        target: [{ reference: "Observation/d2f-f1" }],
        entity: [{ what: { reference: "DocumentReference/d2f-doc-1" } }],
      },
    },
  ],
};

describe("buildFhirGraph (patient-centered, no provenance)", () => {
  it("defaults to full bundle for small PDFs and active page for large PDFs", () => {
    expect(defaultGraphScope(3, SAMPLE_BUNDLE)).toBe("full");
    expect(defaultGraphScope(20, SAMPLE_BUNDLE)).toBe("page");
  });

  it("places Patient at center (0, 0), excludes Provenance, and originates edges from Patient", () => {
    const graph = buildFhirGraph(SAMPLE_BUNDLE, SAMPLE_FINDINGS, {
      scope: "full",
      activePage: 1,
      selectedFindingIds: new Set(["f1"]),
      patientSelected: false,
    });

    // 4 non-Provenance nodes; Provenance is excluded.
    expect(graph.nodes).toHaveLength(4);
    expect(graph.nodes.some((n) => n.data.resourceType === "Provenance")).toBe(false);

    const patientNode = graph.nodes.find((n) => n.id === "Patient/d2f-patient-1");
    expect(patientNode?.position).toEqual({ x: 0, y: 0 });

    // Every spoke node sits away from the origin (radial).
    for (const node of graph.nodes) {
      if (node.id === "Patient/d2f-patient-1") continue;
      const dist = Math.hypot(node.position.x, node.position.y);
      expect(dist).toBeGreaterThan(150);
    }

    // Primary edges originate from Patient outward.
    const edgeLabels = graph.edges.map((e) => `${e.source} -[${e.label}]-> ${e.target}`);
    expect(edgeLabels).toContain("Patient/d2f-patient-1 -[document]-> DocumentReference/d2f-doc-1");
    expect(edgeLabels).toContain("Patient/d2f-patient-1 -[observation]-> Observation/d2f-f1");
    expect(edgeLabels).toContain("Patient/d2f-patient-1 -[condition]-> Condition/d2f-f2");
  });

  it("filters to active page resources in page scope", () => {
    const graph = buildFhirGraph(SAMPLE_BUNDLE, SAMPLE_FINDINGS, {
      scope: "page",
      activePage: 1,
      selectedFindingIds: new Set(),
      patientSelected: false,
    });

    const nodeIds = new Set(graph.nodes.map((n) => n.id));
    expect(nodeIds).toEqual(
      new Set(["Patient/d2f-patient-1", "DocumentReference/d2f-doc-1", "Observation/d2f-f1"]),
    );
  });
});

import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { FhirPane } from "../components/FhirPane";
import type { FhirBundle, FhirResource, Finding } from "../types/contracts";

vi.mock("@xyflow/react", () => ({
  MarkerType: { ArrowClosed: "arrowclosed" },
  Position: { Top: "top", Bottom: "bottom", Left: "left", Right: "right" },
  ReactFlow: ({ nodes }: { nodes: Array<{ id: string }> }) => (
    <div data-testid="mock-react-flow">nodes:{nodes.length}</div>
  ),
  Background: () => null,
  Controls: () => null,
  MiniMap: () => null,
}));

const PATIENT: FhirResource = {
  resourceType: "Patient",
  id: "pat-1",
  name: [{ text: "Testpatient, Charlie" }],
};

const OBS_PLT: FhirResource = {
  resourceType: "Observation",
  id: "d2f-f-plt",
  status: "final",
  code: { coding: [{ system: "http://loinc.org", code: "777-3", display: "Platelets" }] },
  subject: { reference: "Patient/pat-1" },
  effectiveDateTime: "2026-11-09T11:00:00Z",
  valueQuantity: { value: 98, unit: "K/uL" },
  meta: { source: "urn:doc2fhir:document:000:page:9:chars:10-24" },
};

const BUNDLE: FhirBundle = {
  resourceType: "Bundle",
  type: "transaction",
  entry: [{ resource: PATIENT }, { resource: OBS_PLT }],
};

const FINDINGS: Finding[] = [
  {
    finding_id: "f-plt",
    kind: "lab",
    label: "Platelets",
    code: { system: "http://loinc.org", code: "777-3", display: "Platelets" },
    value: 98,
    value_text: "98",
    unit: "K/uL",
    polarity: "affirmed",
    experiencer: "patient",
    certainty: "certain",
    citations: [
      {
        document_id: "0".repeat(64),
        page: 9,
        char_start: 10,
        char_end: 24,
        quote: "Platelets 98 K/uL",
        bboxes: [],
        channel: "rules",
        grounding_status: "exact",
        grounding_score: 1,
      },
    ],
    reconciliation_status: "confirmed_both",
    status: "accepted",
    attributes: {},
  },
];

describe("FhirPane (FHIR R4 Data Explorer)", () => {
  it("renders structured summary table, switches to light-mode Provenance Graph + Inspector, and Raw JSON", async () => {
    const onSelectFindingId = vi.fn();
    const onSelectPatient = vi.fn();
    render(
      <FhirPane
        resources={[OBS_PLT]}
        contextLabel="Page 9"
        bundle={BUNDLE}
        findings={FINDINGS}
        activePage={9}
        pageCount={25}
        selectedFindingIds={new Set()}
        patientSelected={false}
        onSelectFindingId={onSelectFindingId}
        onSelectPatient={onSelectPatient}
      />,
    );

    const summary = screen.getByTestId("fhir-summary");
    expect(summary).toHaveTextContent("Observation/d2f-f-plt");
    expect(summary).toHaveTextContent("Platelets · 98 K/uL");
    expect(summary).toHaveTextContent("p.9");

    fireEvent.click(within(summary).getByText("Observation/d2f-f-plt"));
    expect(onSelectFindingId).toHaveBeenCalledWith("f-plt");

    await act(async () => {
      fireEvent.click(screen.getByRole("tab", { name: /Provenance Graph/ }));
    });
    expect(await screen.findByTestId("mock-react-flow")).toHaveTextContent("nodes:2");
    expect(screen.getByTestId("fhir-inspector-card")).toHaveTextContent("777-3 · Platelets");

    fireEvent.click(screen.getByRole("tab", { name: /Raw JSON/ }));
    expect(screen.getByTestId("fhir-raw-json")).toHaveTextContent('"resourceType": "Observation"');
  });
});

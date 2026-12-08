import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "../App";
import { POLL_INTERVAL_MS } from "../api/client";
import type { RunResponse, SofaReport } from "../types/contracts";
import { STALE_SPO2, TIMELINE } from "./timelineFixture";

const MOCK_SOFA_REPORT: SofaReport = {
  schema_version: "1.0.0",
  guideline: "sofa-1996-sepsis3",
  baseline_mode: "first_day",
  baseline_score: 2,
  source_mode: "combined",
  allow_spo2_fallback: false,
  assume_room_air_fio2: false,
  computed_at: "2026-12-07T00:00:00Z",
  patient: { id: "d2f-pat-1", mrn: "SYN-000456", name: "Testpatient, Charlie", birth_date: null },
  fhir_server: {
    status: "ok",
    base_url: "http://localhost:8080/fhir",
    resources: 3,
    truncated: false,
    error: null,
    fetched_at: "2026-12-07T00:00:00Z",
  },
  days: [],
  max_total_score: null,
  any_sepsis3_alert: false,
  issues: [],
  notice: "Computed deterministically from coded FHIR R4 resources.",
};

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

vi.mock("pdfjs-dist", () => ({
  GlobalWorkerOptions: { workerSrc: "" },
  getDocument: () => ({
    promise: Promise.resolve({
      numPages: 2,
      destroy: () => Promise.resolve(),
      getPage: () =>
        Promise.resolve({
          getViewport: () => ({ width: 612, height: 792 }),
          getTextContent: () => Promise.resolve({ items: [] }),
          render: () => ({ promise: Promise.resolve(), cancel: () => {} }),
        }),
    }),
    destroy: () => Promise.resolve(),
  }),
}));

const UPLOADED_RUN: RunResponse = {
  run_id: "run-123",
  filename: "chart.pdf",
  status: "uploaded",
  message: "Uploaded. Ready to start extraction.",
  pdf_url: "/api/runs/run-123/pdf",
  created_at: "2026-12-06T00:00:00Z",
  updated_at: "2026-12-06T00:00:00Z",
};

const PROCESSING_RUN: RunResponse = {
  ...UPLOADED_RUN,
  status: "processing",
  message: "Processing with LLM — file will be available in a few minutes.",
};

const COMPLETED_SUMMARY: RunResponse = {
  ...UPLOADED_RUN,
  status: "completed",
  message: "Completed.",
  page_count: 2,
  findings_count: 1,
};

const FAILED_SUMMARY: RunResponse = {
  run_id: "run-fail",
  filename: "bad.pdf",
  status: "failed",
  message: "Extraction failed.",
  error: "RuntimeError: Ollama unreachable",
  pdf_url: "/api/runs/run-fail/pdf",
  created_at: "2026-12-05T23:00:00Z",
  updated_at: "2026-12-05T23:01:00Z",
};

const COMPLETED_FULL: RunResponse = {
  ...COMPLETED_SUMMARY,
  findings: {
    schema_version: "1.0.0",
    extracted_at: "2026-12-06T00:01:00Z",
    source: {
      document_id: "0".repeat(64),
      filename: "chart.pdf",
      media_type: "application/pdf",
      page_count: 2,
      size_bytes: 1024,
    },
    patient: {
      name: "Testpatient, Charlie",
      mrn: "SYN-000456",
      birth_date: "1957-02-11",
      citations: [
        {
          document_id: "0".repeat(64),
          page: 1,
          char_start: 0,
          char_end: 20,
          quote: "Testpatient, Charlie",
          bboxes: [{ x0: 0.05, y0: 0.05, x1: 0.25, y1: 0.08 }],
          channel: "rules",
          grounding_status: "exact",
          grounding_score: 1.0,
        },
      ],
    },
    findings: [
      {
        finding_id: "f1",
        kind: "lab",
        label: "Lactate",
        code: { system: "http://loinc.org", code: "2524-7", display: "Lactate" },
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
            bboxes: [{ x0: 0.1, y0: 0.2, x1: 0.3, y1: 0.24 }],
            channel: "llm",
            grounding_status: "exact",
            grounding_score: 1.0,
          },
        ],
        reconciliation_status: "confirmed_both",
        status: "accepted",
        attributes: {},
      },
    ],
    issues: [],
  },
  bundle: {
    resourceType: "Bundle",
    type: "transaction",
    entry: [
      {
        resource: {
          resourceType: "Patient",
          id: "d2f-patient-syn-000456",
          meta: { source: "urn:doc2fhir:document:000:page:1:chars:0-20" },
        },
      },
      {
        resource: {
          resourceType: "Observation",
          id: "d2f-f1",
          subject: { reference: "Patient/d2f-patient-syn-000456" },
          meta: {
            source: "urn:doc2fhir:document:000:page:1:chars:0-18",
            tag: [{ system: "https://doc2fhir.local/fhir/CodeSystem/source-system", code: "doc2fhir" }],
          },
        },
      },
    ],
  },
};

describe("Dashboard -> Upload -> Start Extraction -> 5s Poll -> Open 3-pane viewer", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    window.history.replaceState({}, "", "/");
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("uploads, starts extraction, polls every 5s, opens 3-pane viewer, and returns to dashboard", async () => {
    const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
      if (url === "/api/runs" && (!init || !init.method || init.method === "GET")) {
        // First list call returns an existing failed run; subsequent poll call returns completed
        const listCalls = fetchMock.mock.calls.filter(
          ([u, i]) => u === "/api/runs" && (!i || !i.method || i.method === "GET"),
        ).length;
        return {
          ok: true,
          json: async () => ({
            runs: listCalls === 1 ? [FAILED_SUMMARY] : [COMPLETED_SUMMARY, FAILED_SUMMARY],
          }),
        };
      }
      if (url === "/api/runs" && init?.method === "POST") {
        return { ok: true, json: async () => UPLOADED_RUN };
      }
      if (url === "/api/runs/run-123/start" && init?.method === "POST") {
        return { ok: true, json: async () => PROCESSING_RUN };
      }
      if (url === "/api/runs/run-123") {
        return { ok: true, json: async () => COMPLETED_FULL };
      }
      if (url.startsWith("/api/runs/run-123/timeline")) {
        return { ok: true, json: async () => TIMELINE };
      }
      if (url.startsWith("/api/runs/run-123/sofa")) {
        return { ok: true, json: async () => MOCK_SOFA_REPORT };
      }
      if (url === "/api/runs/run-123/summary") {
        return { ok: false, status: 404, json: async () => ({}) };
      }
      throw new Error(`Unexpected fetch: ${url}`);
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<App />);

    // Dashboard renders and shows the existing failed run
    await act(async () => {
      await Promise.resolve();
    });
    expect(screen.getByTestId("dashboard-view")).toBeInTheDocument();
    expect(screen.getByTestId("run-row-run-fail")).toHaveTextContent("Ollama unreachable");

    // 1. Upload a PDF -> appears as "uploaded" with Start Extraction button
    const input = screen.getByLabelText("Upload clinical PDF");
    const pdfFile = new File(["%PDF-1.4"], "chart.pdf", { type: "application/pdf" });
    await act(async () => {
      fireEvent.change(input, { target: { files: [pdfFile] } });
    });
    const startBtn = screen.getByTestId("start-btn-run-123");
    expect(startBtn).toHaveTextContent("Start Extraction");

    // 2. Click Start Extraction -> moves to Running Now with waiting message
    await act(async () => {
      fireEvent.click(startBtn);
    });
    expect(screen.getByTestId("run-message-run-123")).toHaveTextContent(
      /file will be available in a few minutes/i,
    );

    // 3. Advance 5 seconds -> dashboard polls GET /api/runs -> run completes and shows Open button
    await act(async () => {
      await vi.advanceTimersByTimeAsync(POLL_INTERVAL_MS);
    });
    const openBtn = screen.getByTestId("open-btn-run-123");
    expect(openBtn).toHaveTextContent("Open");

    // 4. Click Open -> launches workspace; switch to Extracted tab for Patient card + findings
    await act(async () => {
      fireEvent.click(openBtn);
    });
    await act(async () => {
      fireEvent.click(screen.getByRole("tab", { name: /^Extracted/ }));
    });
    expect(screen.getByTestId("patient-info-card")).toHaveTextContent("Testpatient, Charlie");
    fireEvent.click(screen.getByTestId("finding-card-f1"));
    expect(screen.getAllByTestId("pdf-highlight-selected").length).toBe(1);

    // Switch to dedicated FHIR R4 Data tab -> inspect summary + lazy Graph
    await act(async () => {
      fireEvent.click(screen.getByRole("tab", { name: /FHIR R4 Data/ }));
    });
    expect(screen.getByTestId("fhir-summary")).toHaveTextContent("Observation/d2f-f1");

    const graphTab = screen.getByRole("tab", { name: /Graph/ });
    await act(async () => {
      fireEvent.click(graphTab);
      await vi.dynamicImportSettled();
    });
    expect(graphTab).toHaveAttribute("aria-selected", "true");
    expect(screen.getByTestId("mock-react-flow")).toHaveTextContent("nodes:2");

    // 5. Click Dashboard -> returns to dashboard
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: /Dashboard/ }));
    });
    expect(screen.getByTestId("dashboard-view")).toBeInTheDocument();
  });
});

describe("Timeline view", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    window.history.replaceState({}, "", "/");
  });

  it("loads the timeline once, links events to the PDF and FHIR panes, and switches back", async () => {
    window.history.replaceState({}, "", "/?run=run-123&view=timeline");
    const fetchMock = vi.fn(async (url: string) => {
      if (url === "/api/runs") return { ok: true, json: async () => ({ runs: [COMPLETED_SUMMARY] }) };
      if (url === "/api/runs/run-123") return { ok: true, json: async () => COMPLETED_FULL };
      if (url === "/api/runs/run-123/timeline") return { ok: true, json: async () => TIMELINE };
      if (url.startsWith("/api/runs/run-123/sofa")) return { ok: true, json: async () => MOCK_SOFA_REPORT };
      if (url === "/api/runs/run-123/summary") return { ok: false, status: 404, json: async () => ({}) };
      throw new Error(`Unexpected fetch: ${url}`);
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<App />);
    await screen.findByTestId("timeline-pane");
    await screen.findByTestId("timeline-day-2026-11-09");
    expect(screen.getByRole("tab", { name: "Trends & Timeline" })).toHaveAttribute("aria-selected", "true");

    // an event from this run selects its finding: PDF highlight + timeline detail
    fireEvent.click(within(screen.getByTestId("timeline-event-Observation/d2f-f1")).getByRole("button"));
    expect(screen.getAllByTestId("pdf-highlight-selected").length).toBe(1);
    expect(screen.getByTestId("timeline-event-detail")).toHaveTextContent("“Lactate 4.2 mmol/L”");

    // a superseded server resource has no finding in this run; its cited boxes are still shown
    await act(async () => {
      fireEvent.click(within(screen.getByTestId(`timeline-event-${STALE_SPO2.id}`)).getByRole("button"));
    });
    expect(screen.getAllByTestId("pdf-highlight-selected").length).toBe(1);

    // back to the extracted pane; returning to the timeline does not fetch it again
    fireEvent.click(screen.getByRole("tab", { name: /^Extracted/ }));
    expect(screen.queryByTestId("timeline-pane")).toBeNull();
    expect(window.location.search).toContain("view=extracted");
    fireEvent.click(screen.getByRole("tab", { name: "Trends & Timeline" }));
    expect(screen.getByTestId("timeline-pane")).toBeInTheDocument();
    expect(fetchMock.mock.calls.filter(([u]) => u === "/api/runs/run-123/timeline").length).toBe(1);
  });

  it("switches scope to the patient, refreshes past the server cache, and writes the clinical course", async () => {
    window.history.replaceState({}, "", "/?run=run-123&view=timeline");
    const patientTimeline = { ...TIMELINE, run_id: "patient:d2f-pat-1", days: [TIMELINE.days[1]] };
    const written = {
      run_id: "run-123",
      status: "ok",
      model: "stub",
      generated_at: "2026-12-07T03:00:00Z",
      sentences: [
        { text: "Lactate was 4.2 mmol/L.", event_ids: ["Observation/d2f-f1"], accepted: true, reasons: [] },
      ],
      accepted: 1,
      rejected: 0,
      events_in_prompt: 5,
      error: null,
      notice: "Written by a language model from the timeline events only.",
    };
    const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
      if (url === "/api/runs") return { ok: true, json: async () => ({ runs: [COMPLETED_SUMMARY] }) };
      if (url === "/api/runs/run-123") return { ok: true, json: async () => COMPLETED_FULL };
      if (url.startsWith("/api/runs/run-123/timeline")) return { ok: true, json: async () => TIMELINE };
      if (url.startsWith("/api/patients/d2f-pat-1/timeline"))
        return { ok: true, json: async () => patientTimeline };
      if (url.startsWith("/api/runs/run-123/sofa") || url.startsWith("/api/patients/d2f-pat-1/sofa"))
        return { ok: true, json: async () => MOCK_SOFA_REPORT };
      if (url === "/api/runs/run-123/summary" && init?.method === "POST")
        return { ok: true, json: async () => written };
      if (url === "/api/runs/run-123/summary") return { ok: false, status: 404, json: async () => ({}) };
      throw new Error(`Unexpected fetch: ${url}`);
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<App />);
    await screen.findByTestId("timeline-day-2026-11-09");

    // the clinical course is written on request, and its event chips select events
    await act(async () => {
      fireEvent.click(screen.getByTestId("clinical-course-generate"));
    });
    const sentences = await screen.findByTestId("clinical-course-sentences");
    expect(sentences).toHaveTextContent("Lactate was 4.2 mmol/L.");
    fireEvent.click(within(sentences).getByRole("button", { name: "Lactate 4.2 mmol/L" }));
    expect(screen.getAllByTestId("pdf-highlight-selected").length).toBe(1);

    // Refresh re-reads the FHIR server
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    });
    expect(fetchMock.mock.calls.map(([u]) => u)).toContain("/api/runs/run-123/timeline?refresh=true");

    // all documents for the patient
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "All documents for patient" }));
    });
    expect(fetchMock.mock.calls.map(([u]) => u)).toContain("/api/patients/d2f-pat-1/timeline");
    await screen.findByText(/written per document/);
    expect(screen.queryByTestId("timeline-day-2026-11-09")).toBeNull();
  });
});

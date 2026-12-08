import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { SofaChartPanel } from "../features/sofa/components/SofaChartPanel";
import type { SofaState } from "../features/sofa/hooks/useSofa";
import type { DailySofa, OrganScore, SofaOrganSystem, SofaReport } from "../types/contracts";

function makeOrgan(
  organ: SofaOrganSystem,
  display_name: string,
  score: number | null,
  resourceId?: string,
  value?: number,
  unit?: string,
): OrganScore {
  return {
    organ,
    display_name,
    score,
    status: score === null ? "missing" : "measured",
    capped_no_resp_support: false,
    note: null,
    evidence:
      resourceId !== undefined
        ? [
            {
              resource_id: resourceId,
              resource_type: "Observation",
              metric: organ,
              value: value ?? null,
              unit: unit ?? null,
              normalized_value: value ?? null,
              normalized_unit: unit ?? null,
              timestamp: "2026-11-09T08:00:00Z",
              source: "run",
              finding_id: null,
              derived: false,
              citations: [{ document_id: "doc1", page: 2, quote: null, bboxes: [] }],
            },
          ]
        : [],
  };
}

function makeDay(
  date: string,
  scores: Record<SofaOrganSystem, number | null>,
  delta: number,
  alert: boolean,
): DailySofa {
  const organs: Record<SofaOrganSystem, OrganScore> = {
    respiration: makeOrgan("respiration", "Respiration", scores.respiration, scores.respiration !== null ? `Observation/pf-${date}` : undefined, 260, "mm[Hg]"),
    coagulation: makeOrgan("coagulation", "Coagulation", scores.coagulation, scores.coagulation !== null ? `Observation/plt-${date}` : undefined, 95, "10*3/uL"),
    liver: makeOrgan("liver", "Liver", scores.liver, scores.liver !== null ? `Observation/bil-${date}` : undefined, 1.8, "mg/dL"),
    cardiovascular: makeOrgan("cardiovascular", "Cardiovascular", scores.cardiovascular, scores.cardiovascular !== null ? `Observation/map-${date}` : undefined, 64, "mm[Hg]"),
    cns: makeOrgan("cns", "Central nervous system", scores.cns, scores.cns !== null ? `Observation/gcs-${date}` : undefined, 14, "{score}"),
    renal: makeOrgan("renal", "Renal", scores.renal, scores.renal !== null ? `Observation/cr-${date}` : undefined, 2.4, "mg/dL"),
  };
  const missing = (Object.keys(organs) as SofaOrganSystem[]).filter((k) => organs[k].score === null);
  const total = (Object.values(organs) as OrganScore[]).reduce((acc, o) => acc + (o.score ?? 0), 0);
  return {
    date,
    total_score: total,
    min_possible_total: total,
    max_possible_total: total + 4 * missing.length,
    measured_domains: 6 - missing.length,
    missing_domains: missing,
    delta_from_baseline: delta,
    sepsis3_alert: alert,
    partial_data: missing.length > 0,
    organs,
  };
}

const SAMPLE_REPORT: SofaReport = {
  schema_version: "1.0.0",
  guideline: "sofa-1996-sepsis3",
  baseline_mode: "first_day",
  baseline_score: 2,
  source_mode: "combined",
  allow_spo2_fallback: false,
  assume_room_air_fio2: false,
  computed_at: "2026-11-11T00:00:00Z",
  patient: { id: "pat-1", mrn: "SYN-000456", name: "Testpatient, Charlie", birth_date: "1960-01-01" },
  fhir_server: {
    status: "ok",
    base_url: "http://localhost:8080/fhir",
    resources: 12,
    truncated: false,
    error: null,
    fetched_at: "2026-11-11T00:00:00Z",
  },
  days: [
    makeDay(
      "2026-11-08",
      { respiration: 0, coagulation: 1, liver: 0, cardiovascular: 0, cns: 0, renal: 1 },
      0,
      false,
    ),
    makeDay(
      "2026-11-09",
      { respiration: 2, coagulation: 2, liver: 1, cardiovascular: 1, cns: null, renal: 2 },
      6,
      true,
    ),
    makeDay(
      "2026-11-10",
      { respiration: 0, coagulation: 1, liver: 0, cardiovascular: 0, cns: 0, renal: 1 },
      0,
      false,
    ),
  ],
  max_total_score: 8,
  any_sepsis3_alert: true,
  issues: [
    {
      severity: "warning",
      code: "undated_sofa_resource",
      message: "Skipped 1 undated observation.",
      date: null,
      organ: null,
      resource: "Observation/undated-1",
    },
  ],
  notice: "Computed deterministically with zero LLM involvement.",
};

function makeState(overrides: Partial<SofaState> = {}): SofaState {
  return {
    report: SAMPLE_REPORT,
    loading: false,
    error: null,
    guideline: "sofa-1996-sepsis3",
    source: "combined",
    baseline: "first_day",
    allowSpo2Fallback: false,
    assumeRoomAirFio2: false,
    setGuideline: vi.fn(),
    setSource: vi.fn(),
    setBaseline: vi.fn(),
    setAllowSpo2Fallback: vi.fn(),
    setAssumeRoomAirFio2: vi.fn(),
    refresh: vi.fn(),
    ...overrides,
  };
}

describe("SofaChartPanel", () => {
  it("renders SVG trajectory, Sepsis-3 alert, partial-data range, and interactive 6-organ breakdown", () => {
    const onSelectResourceId = vi.fn();
    const onSelectDay = vi.fn();
    render(
      <SofaChartPanel
        sofa={makeState()}
        selectedEventId={null}
        onSelectResourceId={onSelectResourceId}
        onSelectDay={onSelectDay}
      />,
    );

    expect(screen.getByTestId("sofa-chart-svg")).toBeInTheDocument();
    expect(screen.getByTestId("sofa-sepsis3-alert")).toHaveTextContent(/Sepsis-3 Alert/i);

    // Defaults to latest day (2026-11-10)
    expect(screen.getByTestId("sofa-breakdown-2026-11-10")).toBeInTheDocument();

    // Click peak/alert partial-data day (2026-11-09)
    fireEvent.click(screen.getByTestId("sofa-point-2026-11-09"));
    expect(onSelectDay).toHaveBeenCalledWith("2026-11-09");
    const breakdown = screen.getByTestId("sofa-breakdown-2026-11-09");
    expect(within(breakdown).getByTestId("sofa-day-total")).toHaveTextContent("SOFA 8 / 24");
    expect(breakdown).toHaveTextContent("5/6 organs · Range 8–12");
    expect(within(breakdown).getByTestId("sofa-organ-row-cns")).toHaveTextContent("Not measured");

    // Clicking an organ evidence chip selects the driving FHIR resource
    fireEvent.click(within(breakdown).getByTestId("sofa-evidence-Observation/cr-2026-11-09"));
    expect(onSelectResourceId).toHaveBeenCalledWith("Observation/cr-2026-11-09");
  });

  it("supports keyboard navigation across days and control toggles", () => {
    const state = makeState();
    render(<SofaChartPanel sofa={state} selectedEventId={null} />);

    const svg = screen.getByTestId("sofa-chart-svg");
    fireEvent.keyDown(svg, { key: "ArrowLeft" });
    expect(screen.getByTestId("sofa-breakdown-2026-11-09")).toBeInTheDocument();
    fireEvent.keyDown(svg, { key: "Home" });
    expect(screen.getByTestId("sofa-breakdown-2026-11-08")).toBeInTheDocument();
    fireEvent.keyDown(svg, { key: "End" });
    expect(screen.getByTestId("sofa-breakdown-2026-11-10")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "SOFA-2 (2025)" }));
    expect(state.setGuideline).toHaveBeenCalledWith("sofa-2-2025");

    fireEvent.click(screen.getByRole("button", { name: "FHIR Server" }));
    expect(state.setSource).toHaveBeenCalledWith("server");

    fireEvent.click(screen.getByRole("button", { name: "Zero (0)" }));
    expect(state.setBaseline).toHaveBeenCalledWith("zero");
  });

  it("renders error and empty states cleanly", () => {
    const { rerender } = render(
      <SofaChartPanel sofa={makeState({ report: null, error: "Server error 500" })} selectedEventId={null} />,
    );
    expect(screen.getByTestId("sofa-error")).toHaveTextContent("Server error 500");

    rerender(
      <SofaChartPanel
        sofa={makeState({ report: { ...SAMPLE_REPORT, days: [], max_total_score: null, any_sepsis3_alert: false } })}
        selectedEventId={null}
      />,
    );
    expect(screen.getByTestId("sofa-empty")).toHaveTextContent(/No dated SOFA organ observations/i);
  });
});

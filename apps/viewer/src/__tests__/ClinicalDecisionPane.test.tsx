import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ClinicalDecisionPane } from "../components/ClinicalDecisionPane";
import type { SofaState } from "../features/sofa/hooks/useSofa";
import type { SofaReport } from "../types/contracts";
import { TIMELINE } from "./timelineFixture";

const REPORT: SofaReport = {
  schema_version: "1.0.0",
  guideline: "sofa-2-2025",
  baseline_mode: "zero",
  baseline_score: 0,
  source_mode: "combined",
  allow_spo2_fallback: false,
  assume_room_air_fio2: true,
  computed_at: "2026-11-11T00:00:00Z",
  patient: { id: "d2f-pat-1", mrn: "SYN-000456", name: "Testpatient, Charlie", birth_date: "1957-02-11" },
  fhir_server: {
    status: "ok",
    base_url: "http://localhost:8080/fhir",
    resources: 12,
    truncated: false,
    error: null,
    fetched_at: "2026-11-11T00:00:00Z",
  },
  days: [],
  max_total_score: 9,
  any_sepsis3_alert: true,
  issues: [],
  notice: "Deterministic SOFA.",
};

const SOFA_STATE: SofaState = {
  report: REPORT,
  loading: false,
  error: null,
  guideline: "sofa-2-2025",
  source: "combined",
  baseline: "zero",
  allowSpo2Fallback: false,
  assumeRoomAirFio2: true,
  setGuideline: vi.fn(),
  setSource: vi.fn(),
  setBaseline: vi.fn(),
  setAllowSpo2Fallback: vi.fn(),
  setAssumeRoomAirFio2: vi.fn(),
  refresh: vi.fn(),
};

describe("ClinicalDecisionPane", () => {
  it("renders patient header badges, SOFA card, key clinical signals, and navigation actions", () => {
    const onSelectEvent = vi.fn();
    const onViewAllTrends = vi.fn();
    const onOpenReviewQueue = vi.fn();

    render(
      <ClinicalDecisionPane
        patient={null}
        timeline={TIMELINE}
        sofa={SOFA_STATE}
        heldCount={4}
        selectedEventId={null}
        onSelectEvent={onSelectEvent}
        onViewAllTrends={onViewAllTrends}
        onOpenReviewQueue={onOpenReviewQueue}
      />,
    );

    expect(screen.getByTestId("patient-header-card")).toHaveTextContent("Testpatient, Charlie");
    expect(screen.getByTestId("header-sepsis3-badge")).toHaveTextContent(/Sepsis-3 Alert/i);
    expect(screen.getByTestId("sofa-chart-panel")).toBeInTheDocument();
    expect(screen.getByTestId("key-clinical-signals")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /View all \d+ trends/ }));
    expect(onViewAllTrends).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole("button", { name: /Open Review Queue/ }));
    expect(onOpenReviewQueue).toHaveBeenCalledTimes(1);
  });
});

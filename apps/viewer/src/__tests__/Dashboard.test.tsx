import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { Dashboard } from "../components/Dashboard";
import type { RunResponse } from "../types/contracts";

const RUNS: RunResponse[] = [
  {
    run_id: "53c49c04",
    filename: "chart_3day_sepsis.pdf",
    status: "uploaded",
    message: "Ready",
    pdf_url: "/api/runs/53c49c04/pdf",
    created_at: "2026-12-06T00:18:00Z",
    updated_at: "2026-12-06T00:18:00Z",
  },
  {
    run_id: "fc895326",
    filename: "chart_18day_sepsis.pdf",
    status: "completed",
    message: "Completed",
    pdf_url: "/api/runs/fc895326/pdf",
    page_count: 35,
    findings_count: 809,
    created_at: "2026-12-06T23:00:00Z",
    updated_at: "2026-12-07T00:38:00Z",
  },
  {
    run_id: "2a0cbd96",
    filename: "sample.pdf",
    status: "completed",
    message: "Completed",
    pdf_url: "/api/runs/2a0cbd96/pdf",
    page_count: 3,
    findings_count: 17,
    created_at: "2026-12-06T18:00:00Z",
    updated_at: "2026-12-06T18:50:00Z",
  },
];

describe("Dashboard (Material-3 Clinical PDF Extraction Dashboard)", () => {
  it("shows pipeline KPI counts, filters by status and search query, and triggers actions", () => {
    const onStartExtraction = vi.fn();
    const onOpenRun = vi.fn();
    const onRefresh = vi.fn();

    render(
      <Dashboard
        runs={RUNS}
        uploading={false}
        errorBanner={null}
        onUpload={vi.fn()}
        onStartExtraction={onStartExtraction}
        onOpenRun={onOpenRun}
        onRefresh={onRefresh}
      />,
    );

    expect(screen.getByTestId("kpi-ready-count")).toHaveTextContent("1");
    expect(screen.getByTestId("kpi-running-count")).toHaveTextContent("0");
    expect(screen.getByTestId("kpi-completed-count")).toHaveTextContent("2");

    // Status tab filtering
    fireEvent.click(screen.getByRole("tab", { name: "Ready (1)" }));
    expect(screen.getByTestId("run-row-53c49c04")).toBeInTheDocument();
    expect(screen.queryByTestId("run-row-fc895326")).toBeNull();

    fireEvent.click(screen.getByRole("tab", { name: "Completed (2)" }));
    expect(screen.queryByTestId("run-row-53c49c04")).toBeNull();
    expect(screen.getByTestId("run-row-fc895326")).toBeInTheDocument();

    // Search filtering by ID or filename
    fireEvent.click(screen.getByRole("tab", { name: "All Charts (3)" }));
    fireEvent.change(screen.getByLabelText("Filter clinical charts"), { target: { value: "18day" } });
    expect(screen.getByTestId("run-row-fc895326")).toBeInTheDocument();
    expect(screen.queryByTestId("run-row-2a0cbd96")).toBeNull();

    // Actions
    fireEvent.click(screen.getByTestId("open-btn-fc895326"));
    expect(onOpenRun).toHaveBeenCalledWith("fc895326");

    fireEvent.change(screen.getByLabelText("Filter clinical charts"), { target: { value: "" } });
    fireEvent.click(screen.getByTestId("start-btn-53c49c04"));
    expect(onStartExtraction).toHaveBeenCalledWith("53c49c04");

    fireEvent.click(screen.getByLabelText("Refresh dashboard"));
    expect(onRefresh).toHaveBeenCalledTimes(1);
  });
});

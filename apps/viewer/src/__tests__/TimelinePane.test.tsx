import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { TimelinePane } from "../components/TimelinePane";
import { DOC, ENCOUNTER, LACTATE_1, STALE_SPO2, TIMELINE } from "./timelineFixture";

function renderPane(overrides: Partial<Parameters<typeof TimelinePane>[0]> = {}) {
  const onSelectEvent = vi.fn();
  const utils = render(
    <TimelinePane
      timeline={TIMELINE}
      loading={false}
      error={null}
      documentId={DOC}
      selectedEventId={null}
      onSelectEvent={onSelectEvent}
      onRefresh={() => {}}
      {...overrides}
    />,
  );
  return { ...utils, onSelectEvent };
}

describe("TimelinePane", () => {
  it("shows the patient, sources, days in order, undated and superseded apart", () => {
    renderPane();
    expect(screen.getByTestId("timeline-header")).toHaveTextContent("Testpatient, Charlie");
    expect(screen.getByTestId("timeline-server-status")).toHaveTextContent(
      "FHIR server · read · 3 resources",
    );

    const day1 = screen.getByTestId("timeline-day-2026-11-09");
    expect(day1).toHaveTextContent("Mon, Nov 9, 2026");
    const rows = within(day1).getAllByTestId(/^timeline-event-/);
    expect(rows.map((r) => r.dataset.testid)).toEqual([
      `timeline-event-${ENCOUNTER.id}`,
      "timeline-event-Observation/d2f-t1",
      `timeline-event-${LACTATE_1.id}`,
    ]);
    // a server-only resource without a page citation is marked, not hidden
    expect(rows[0]).toHaveTextContent("FHIR server");
    expect(rows[0]).toHaveTextContent("uncited");
    expect(rows[2]).toHaveTextContent("22:15");
    expect(rows[2]).toHaveTextContent("4.2 mmol/L");
    expect(rows[2]).toHaveTextContent("p.1");

    expect(screen.getByTestId("timeline-undated")).toHaveTextContent("No date or time in the source");
    expect(screen.getByTestId("timeline-superseded")).toHaveTextContent("earlier extraction of this PDF");
    expect(screen.getByTestId("timeline-superseded")).toHaveTextContent("SpO2");
    // superseded values never reach the trends
    expect(within(screen.getByTestId("trend-grid")).queryByText("SpO2")).toBeNull();
  });

  it("filters by category chip and by text, and reports the shown count", () => {
    renderPane();
    expect(screen.getByTestId("timeline-shown-count")).toHaveTextContent("5 events");
    fireEvent.click(screen.getByRole("button", { name: /Labs/ }));
    expect(screen.getByTestId("timeline-shown-count")).toHaveTextContent("3 events");
    expect(screen.queryByTestId("timeline-day-2026-11-10")).toBeNull();
    fireEvent.change(screen.getByLabelText("Filter timeline events"), { target: { value: "sepsis" } });
    expect(screen.getByTestId("timeline-shown-count")).toHaveTextContent("1 events");
  });

  it("selects events from rows and from trend points, and expands the selected one", () => {
    const { onSelectEvent, rerender } = renderPane();
    fireEvent.click(within(screen.getByTestId(`timeline-event-${LACTATE_1.id}`)).getByRole("button"));
    expect(onSelectEvent).toHaveBeenCalledWith(LACTATE_1);

    const svg = within(screen.getByTestId("trend-grid")).getByRole("img");
    expect(svg).toHaveAccessibleName(/Lactate: 2 values from 2.1 to 4.2 mmol\/L/);
    fireEvent.keyDown(svg, { key: "Enter" });
    expect(onSelectEvent).toHaveBeenLastCalledWith(TIMELINE.days[1].events[0]);

    rerender(
      <TimelinePane
        timeline={TIMELINE}
        loading={false}
        error={null}
        documentId={DOC}
        selectedEventId={STALE_SPO2.id}
        onSelectEvent={onSelectEvent}
        onRefresh={() => {}}
      />,
    );
    const detail = screen.getByTestId("timeline-event-detail");
    expect(detail).toHaveTextContent("“SpO2 9”");
    expect(detail).toHaveTextContent("FHIR server");
  });

  it("shows loading and errors", () => {
    renderPane({ timeline: null, loading: true });
    expect(screen.getByText("Building the patient timeline…")).toBeInTheDocument();
    renderPane({ timeline: null, error: "Run is processing" });
    expect(screen.getByRole("alert")).toHaveTextContent("Run is processing");
  });

  it("shows a fact restated on two pages as one row with both pages", () => {
    const restated = {
      ...LACTATE_1,
      id: "Observation/d2f-f1b",
      citations: [{ ...LACTATE_1.citations[0], page: 9, quote: "Lactate 4.2" }],
    };
    const day = TIMELINE.days[0];
    renderPane({
      timeline: { ...TIMELINE, days: [{ ...day, events: [...day.events, restated] }, TIMELINE.days[1]] },
      selectedEventId: restated.id,
    });
    const row = screen.getByTestId(`timeline-event-${LACTATE_1.id}`);
    expect(row).toHaveTextContent("×2");
    expect(row).toHaveTextContent("p.1p.9");
    expect(screen.queryByTestId(`timeline-event-${restated.id}`)).toBeNull();
    expect(screen.getByTestId("timeline-day-2026-11-09")).toHaveTextContent("3 facts");
    // selecting either mention expands the row with both citations
    const detail = within(row).getByTestId("timeline-event-detail");
    expect(detail).toHaveTextContent("“Lactate 4.2 mmol/L”");
    expect(detail).toHaveTextContent("“Lactate 4.2”");
  });

  it("draws lanes: mention spans say documented, a stated period without an end says so", () => {
    const { onSelectEvent } = renderPane();
    const ed = screen.getByTestId("lane-location:ed");
    expect(ed).toHaveTextContent("Emergency Department");
    expect(ed).toHaveTextContent("end not stated");
    expect(ed.querySelector(".lane-bar.is-open")).not.toBeNull();

    const dx = screen.getByTestId("lane-condition:hyperlactatemia");
    expect(dx).toHaveTextContent("3 mentions, documented Mon, Nov 9, 2026 22:15 → Tue, Nov 10, 2026");
    const marks = within(dx).getAllByRole("button");
    expect(marks).toHaveLength(2);
    fireEvent.mouseEnter(marks[1]);
    expect(dx).toHaveTextContent("Tue, Nov 10, 2026");
    fireEvent.click(marks[0]);
    expect(onSelectEvent).toHaveBeenCalledWith(LACTATE_1);

    // a drug lane counts administrations, has no status badge, and sits between location and problems
    const med = screen.getByTestId("lane-medication:rxnorm|7512");
    expect(med).toHaveTextContent("1 administration, Mon, Nov 9, 2026 22:15");
    expect(med.querySelector(".lane-status")).toBeNull();
    const titles = screen.getAllByText(/^(Location|Medications|Problems)$/).map((n) => n.textContent);
    expect(titles).toEqual(["Location", "Medications", "Problems"]);
  });
});

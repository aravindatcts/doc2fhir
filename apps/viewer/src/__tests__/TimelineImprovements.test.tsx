import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { summaryReasonText } from "../components/ClinicalCoursePanel";
import { TimelinePane, reasonText, type SummaryState } from "../components/TimelinePane";
import { flagText, seriesTimeDomain, sparkGeometry } from "../lib/timeline";
import type { ClinicalSummary, ReviewTimelineEvent, TimelineEvent, TimelineResponse } from "../types/contracts";
import { DOC, LACTATE_1, LACTATE_2, TIMELINE } from "./timelineFixture";

const RANGE = { low: 0.5, high: 2.2, unit: "mmol/L", text: "Ref 0.5-2.2" };

const FLAGGED_1 = {
  ...LACTATE_1,
  interpretation: "H",
  reference_range: RANGE,
  flag: "high" as const,
  flag_basis: "printed" as const,
};

const TEMPERATURE: TimelineEvent = {
  ...LACTATE_1,
  id: "Observation/d2f-t1",
  category: "vital",
  label: "Body temperature",
  code: { system: "http://loinc.org", code: "8310-5", display: "Body temperature" },
  time: "2026-11-09T21:00:00-08:00",
  value: 101.2,
  unit: "F",
  unit_code: "[degF]",
};

const HELD: ReviewTimelineEvent = {
  ...LACTATE_1,
  id: "Finding/held1",
  resource_type: "Finding",
  category: "medication",
  label: "Vancomycin",
  value: 1250,
  unit: "mg",
  status: "needs_review",
  time: "2026-11-10T09:00",
  finding_id: "held1",
  reason: "medication_not_administered:Held",
};

const WITH_FLAGS: TimelineResponse = {
  ...TIMELINE,
  sources: {
    ...TIMELINE.sources,
    fhir_server: { ...TIMELINE.sources.fhir_server, fetched_at: "2026-12-07T03:10:00Z", cached: true },
  },
  days: [
    { ...TIMELINE.days[0], events: [TIMELINE.days[0].events[0], TIMELINE.days[0].events[1], FLAGGED_1, TEMPERATURE] },
    TIMELINE.days[1],
  ],
  series: [
    {
      ...TIMELINE.series[0],
      reference_range: RANGE,
      points: [
        { ...TIMELINE.series[0].points[0], flag: "high", flag_basis: "printed" },
        { ...TIMELINE.series[0].points[1], value: 2.1 },
      ],
    },
    {
      key: "http://loinc.org|8310-5",
      label: "Body temperature",
      unit: "Cel",
      converted_from: ["F"],
      points: [
        {
          time: "2026-11-09T21:00:00-08:00",
          time_precision: "datetime",
          value: 38.4,
          event_id: TEMPERATURE.id,
          original_value: 101.2,
          original_unit: "F",
        },
      ],
    },
  ],
  review: [HELD],
  spans: [
    ...TIMELINE.spans,
    {
      key: "review:medication",
      kind: "review",
      label: "medication",
      code: null,
      status: null,
      start: HELD.time!,
      start_precision: "local_datetime",
      end: HELD.time,
      end_precision: "local_datetime",
      end_stated: false,
      basis: "marks",
      count: 1,
      marks: [{ time: HELD.time!, time_precision: "local_datetime", event_id: HELD.id }],
      pages: [1],
    },
  ],
};

const SUMMARY: ClinicalSummary = {
  run_id: "run-123",
  status: "ok",
  model: "stub",
  generated_at: "2026-12-07T03:00:00Z",
  sentences: [
    { text: "Lactate was 4.2 mmol/L at 22:15.", event_ids: [LACTATE_1.id], accepted: true, reasons: [] },
    {
      text: "Lactate peaked at 6.0 mmol/L.",
      event_ids: [LACTATE_1.id],
      accepted: false,
      reasons: ["number_not_in_cited_events:6.0"],
    },
  ],
  accepted: 1,
  rejected: 1,
  events_in_prompt: 4,
  error: null,
  notice: "Written by a language model from the timeline events only.",
};

function renderPane(overrides: Partial<Parameters<typeof TimelinePane>[0]> = {}) {
  const onSelectEvent = vi.fn();
  const utils = render(
    <TimelinePane
      timeline={WITH_FLAGS}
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

describe("printed flags and reference ranges", () => {
  it("labels a flag with an icon and letter, and says where it came from", () => {
    expect(flagText("high", "printed")).toEqual({ short: "▲ H", title: "High: flag printed on the report" });
    expect(flagText("low", "range", { text: "Ref 3.5-5.1" })?.title).toBe(
      "Low: outside the printed reference range (Ref 3.5-5.1); computed, not printed",
    );
    expect(flagText(null, null)).toBeNull();
  });

  it("puts the printed range in the y scale and returns it as a band", () => {
    const s = WITH_FLAGS.series[0];
    const geo = sparkGeometry(s, seriesTimeDomain([s])!, 100, 40, 0);
    // values 2.1..4.2 and range 0.5..2.2: the scale runs 0.5..4.2
    expect(geo.band).not.toBeNull();
    expect(geo.band!.bottom).toBe(40);
    expect(geo.band!.top).toBeCloseTo(40 - ((2.2 - 0.5) / (4.2 - 0.5)) * 40, 0);
    expect(geo.points[0].flag).toBe("high");
  });

  it("shows the flag on the event row and the trend tile, with the band and the converted note", () => {
    renderPane();
    const row = screen.getByTestId(`timeline-event-${LACTATE_1.id}`);
    expect(within(row).getByTestId("event-flag")).toHaveTextContent("▲ H");
    expect(within(row).getByTestId("event-flag")).toHaveAttribute("title", "High: flag printed on the report");
    const tile = screen.getByTestId("trend-http://loinc.org|2524-7-mmol/L");
    expect(within(tile).getByTestId("trend-band")).toBeInTheDocument();
    expect(tile).toHaveTextContent("Reference range 0.5–2.2 mmol/L");
    expect(tile).toHaveTextContent("Within reference range");
    // the latest lactate (2.1) is not flagged
    expect(within(tile).queryByTestId("trend-flag")).toBeNull();
    expect(screen.getByTestId("trend-http://loinc.org|8310-5-Cel")).toHaveTextContent("converted from F");
    expect(screen.getByTestId("trend-http://loinc.org|8310-5-Cel")).toHaveTextContent("Reference range unavailable");
    fireEvent.keyDown(within(tile).getByRole("img"), { key: "ArrowLeft" });
    expect(within(tile).getByRole("tooltip")).toHaveTextContent("2 mmol/L above upper limit");
    expect(within(tile).getByRole("status")).toHaveTextContent("2 mmol/L above upper limit");
  });

  it("uses a result's own reference limits when the reports differ", () => {
    const lowerLimit = { low: 3, high: null, unit: "mmol/L", text: null };
    renderPane({ timeline: {
      ...WITH_FLAGS,
      days: WITH_FLAGS.days.map((day) => ({ ...day, events: day.events.map((event) =>
        event.id === LACTATE_2.id ? { ...event, reference_range: lowerLimit } : event,
      ) })),
      series: [{ ...WITH_FLAGS.series[0], reference_range: null }],
    } });
    const tile = screen.getByTestId("trend-http://loinc.org|2524-7-mmol/L");
    expect(within(tile).queryByTestId("trend-band")).toBeNull();
    expect(tile).toHaveTextContent("Reference lower limit 3 mmol/L");
    expect(tile).toHaveTextContent("0.9 mmol/L below lower limit");
    fireEvent.keyDown(within(tile).getByRole("img"), { key: "ArrowLeft" });
    expect(within(tile).getByRole("tooltip")).toHaveTextContent("Reference range 0.5–2.2 mmol/L");
  });

  it("compares converted readings in their reported unit and skips incompatible ranges", () => {
    const temperature = { ...TEMPERATURE, reference_range: { low: null, high: 100, unit: "[degF]", text: null } };
    const timeline = (event: typeof temperature): TimelineResponse => ({
      ...WITH_FLAGS,
      days: [{ ...WITH_FLAGS.days[0], events: [event] }],
      series: [WITH_FLAGS.series[1]],
    });
    const test = renderPane({ timeline: timeline(temperature) });
    const tile = screen.getByTestId("trend-http://loinc.org|8310-5-Cel");
    expect(tile).toHaveTextContent("Reference upper limit 100 F");
    expect(tile).toHaveTextContent("1.2 F above upper limit");
    test.unmount();
    renderPane({ timeline: timeline({ ...temperature, reference_range: { ...temperature.reference_range, unit: "Cel" } }) });
    expect(screen.getByTestId("trend-http://loinc.org|8310-5-Cel")).toHaveTextContent("Reference range unavailable");
    expect(screen.queryByText(/above upper limit/)).toBeNull();
  });

  it("shows when the FHIR server was read and that it came from the cache", () => {
    renderPane();
    expect(screen.getByTestId("timeline-server-status")).toHaveTextContent(/cached, read/);
  });
});

describe("review items", () => {
  it("are listed apart with their reason, and drawn as marks only in a review lane", () => {
    const { onSelectEvent } = renderPane();
    const list = screen.getByTestId("timeline-review");
    expect(list).toHaveTextContent("Awaiting review (1)");
    expect(list).toHaveTextContent("Vancomycin");
    expect(list).toHaveTextContent("Not documented as given (Held)");
    // never on a day
    expect(screen.getByTestId("timeline-day-2026-11-10")).not.toHaveTextContent("Vancomycin");
    const lane = screen.getByTestId("lane-review:medication");
    expect(lane.querySelector(".lane-bar")).toBeNull();
    fireEvent.click(within(lane).getByRole("button", { name: /awaiting review/ }));
    expect(onSelectEvent).toHaveBeenCalledWith(HELD);
  });

  it("reason codes read as words, keeping the detail", () => {
    expect(reasonText("concept_not_in_catalog")).toBe("Not in the terminology catalog, so not coded");
    expect(reasonText("medication_not_administered:Held; dose_not_stated")).toBe(
      "Not documented as given (Held); No dose stated",
    );
    expect(reasonText("something_new")).toBe("something_new");
  });
});

describe("scope switch", () => {
  it("is offered only with a handler, and reports the chosen scope", () => {
    const { rerender } = renderPane();
    expect(screen.queryByRole("group", { name: "Timeline scope" })).toBeNull();
    const onScopeChange = vi.fn();
    rerender(
      <TimelinePane
        timeline={{ ...WITH_FLAGS, runs: [
          { run_id: "a", filename: "a.pdf", document_id: DOC, created_at: null },
          { run_id: "b", filename: "b.pdf", document_id: "1".repeat(64), created_at: null },
        ] }}
        loading={false}
        error={null}
        documentId={DOC}
        selectedEventId={null}
        onSelectEvent={() => {}}
        onRefresh={() => {}}
        scope="patient"
        onScopeChange={onScopeChange}
      />,
    );
    expect(screen.getByRole("button", { name: "All documents for patient" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    expect(screen.getByTestId("timeline-header")).toHaveTextContent("2 documents");
    fireEvent.click(screen.getByRole("button", { name: "This document" }));
    expect(onScopeChange).toHaveBeenCalledWith("run");
  });
});

describe("clinical course", () => {
  const state = (summary: ClinicalSummary | null, extra: Partial<SummaryState> = {}): SummaryState => ({
    summary,
    loading: false,
    error: null,
    ...extra,
  });

  it("offers to write one when none exists", () => {
    const onGenerateSummary = vi.fn();
    renderPane({ summary: state(null), onGenerateSummary });
    fireEvent.click(screen.getByTestId("clinical-course-generate"));
    expect(onGenerateSummary).toHaveBeenCalled();
    expect(screen.queryByTestId("clinical-course-sentences")).toBeNull();
  });

  it("shows accepted sentences with event chips, the notice, and rejected sentences with reasons", () => {
    const { onSelectEvent } = renderPane({ summary: state(SUMMARY), onGenerateSummary: () => {} });
    const panel = screen.getByTestId("clinical-course");
    expect(panel).toHaveTextContent("Written by a language model");
    const sentences = screen.getByTestId("clinical-course-sentences");
    expect(sentences).toHaveTextContent("Lactate was 4.2 mmol/L at 22:15.");
    expect(sentences).not.toHaveTextContent("6.0");
    fireEvent.click(within(sentences).getByRole("button", { name: "Lactate 4.2 mmol/L" }));
    expect(onSelectEvent).toHaveBeenCalledWith(FLAGGED_1);
    const rejected = screen.getByTestId("clinical-course-rejected");
    expect(rejected).toHaveTextContent("Rejected sentences (1)");
    expect(rejected).toHaveTextContent("the number 6.0 is not in the cited events");
  });

  it("says so when no sentence passed", () => {
    renderPane({
      summary: state({ ...SUMMARY, status: "no_grounded_sentences", sentences: [SUMMARY.sentences[1]] }),
      onGenerateSummary: () => {},
    });
    expect(screen.getByTestId("clinical-course-status")).toHaveTextContent("no sentence that passed");
    expect(screen.queryByTestId("clinical-course-sentences")).toBeNull();
  });

  it("is per document: not shown in the patient scope", () => {
    renderPane({
      summary: state(SUMMARY),
      onGenerateSummary: () => {},
      scope: "patient",
      onScopeChange: () => {},
    });
    expect(screen.queryByTestId("clinical-course")).toBeNull();
    expect(screen.getByText(/written per document/)).toBeInTheDocument();
  });

  it("summary reason codes read as words", () => {
    expect(summaryReasonText("concept_not_in_cited_events:septic shock")).toBe(
      "“septic shock” is not in the cited events",
    );
    expect(summaryReasonText("unknown_event:E99")).toBe("cites E99, which is not a timeline event");
  });
});

// keep the unused fixture import meaningful: the second lactate is unflagged on the day list
it("an unflagged value has no flag badge", () => {
  renderPane();
  expect(
    within(screen.getByTestId(`timeline-event-${LACTATE_2.id}`)).queryByTestId("event-flag"),
  ).toBeNull();
});

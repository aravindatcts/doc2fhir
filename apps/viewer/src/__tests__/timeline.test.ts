import { describe, expect, it } from "vitest";
import {
  CATEGORY_ORDER,
  categoryCounts,
  filterDays,
  formatDayHeading,
  formatEventTime,
  formatMoment,
  formatValue,
  groupEvents,
  groupPages,
  parseWallClock,
  precisionOf,
  seriesTimeDomain,
  sparkGeometry,
  dayTicks,
  domainPercent,
  timelineDomain,
} from "../lib/timeline";
import { DOC, LACTATE_1, LACTATE_2, TEMP, TIMELINE } from "./timelineFixture";

const ALL = { categories: new Set(CATEGORY_ORDER), query: "", source: "all" as const };

describe("timeline helpers", () => {
  it("shows times as written, never inventing a time of day", () => {
    expect(formatEventTime("2026-11-09T22:15", "local_datetime")).toMatchObject({
      clock: "22:15",
      zone: null,
    });
    expect(formatEventTime("2026-11-09T21:00:00-08:00", "datetime")).toMatchObject({
      clock: "21:00",
      zone: "-08:00",
    });
    expect(formatEventTime("2026-11-10", "date").clock).toBe("—");
    expect(formatEventTime("2026-11-10", "date").title).toMatch(/only a date/);
    expect(formatEventTime(null, null).title).toBe("No time in the source");
  });

  it("formats day headings at the precision the source gives", () => {
    expect(formatDayHeading({ date: "2026-11-09", precision: "date" })).toBe("Mon, Nov 9, 2026");
    expect(formatDayHeading({ date: "2019-04", precision: "month" })).toBe("Apr 2019 (month only)");
    expect(formatDayHeading({ date: "2019", precision: "year" })).toBe("2019 (year only)");
    expect(formatMoment("2026-11-09T21:00:00-08:00", "datetime")).toBe("Mon, Nov 9, 2026 21:00 -08:00");
    expect(formatMoment("2026-11-10", "date")).toBe("Tue, Nov 10, 2026");
  });

  it("reads precision and wall-clock time without applying zones", () => {
    expect(
      ["2019", "2019-04", "2019-04-02", "2019-04-02T10:00", "2019-04-02T10:00Z"].map(precisionOf),
    ).toEqual(["year", "month", "date", "local_datetime", "datetime"]);
    expect(parseWallClock("2026-11-09T21:00:00-08:00")).toBe(parseWallClock("2026-11-09T21:00"));
    expect(parseWallClock("2026-11-09")).toBeLessThan(parseWallClock("2026-11-09T00:01")!);
    expect(formatValue({ value: 4.2, unit: "mmol/L" })).toBe("4.2 mmol/L");
    expect(formatValue({ value: null, unit: null })).toBeNull();
  });

  it("filters by category, source and text", () => {
    const counts = categoryCounts(TIMELINE);
    expect(counts.get("lab")).toBe(2);
    expect(counts.get("condition")).toBe(1); // undated events are counted too

    const labsOnly = filterDays(TIMELINE.days, { ...ALL, categories: new Set(["lab"]) });
    expect(labsOnly.flatMap((d) => d.events.map((e) => e.id))).toEqual([LACTATE_1.id, "Observation/d2f-f2"]);

    const serverOnly = filterDays(TIMELINE.days, { ...ALL, source: "server_only" });
    expect(serverOnly.flatMap((d) => d.events.map((e) => e.id))).toEqual(["Encounter/enc1"]);

    const byQuote = filterDays(TIMELINE.days, { ...ALL, query: "temp 101" });
    expect(byQuote.flatMap((d) => d.events.map((e) => e.id))).toEqual([TEMP.id]);
  });

  it("lays sparkline points on a shared time axis", () => {
    const domain = seriesTimeDomain(TIMELINE.series)!;
    const firstSeries = TIMELINE.series[0];
    if (!firstSeries) throw new Error("expected series[0]");
    const geo = sparkGeometry(firstSeries, domain, 100, 40, 0);
    expect(geo.points.map((p) => p.x)).toEqual([0, 100]);
    expect(geo.points.map((p) => p.y)).toEqual([0, 40]); // highest value at the top
    expect(geo.path).toBe("M0,0 L100,40");
    expect([geo.min, geo.max]).toEqual([2.1, 4.2]);
  });

  it("groups repeated mentions of one fact, never different values or times", () => {
    const baseCit = LACTATE_1.citations[0];
    if (!baseCit) throw new Error("expected citation");
    const restated = {
      ...LACTATE_1,
      id: "Observation/d2f-f1b",
      finding_id: "f1b",
      citations: [{ ...baseCit, page: 9 }],
    };
    const otherValue = { ...restated, id: "Observation/d2f-f1c", value: 4.3 };
    const groups = groupEvents([LACTATE_1, TEMP, restated, otherValue, LACTATE_2]);
    expect(groups.map((g) => g.events.map((e) => e.id))).toEqual([
      [LACTATE_1.id, restated.id],
      [TEMP.id],
      [otherValue.id],
      [LACTATE_2.id],
    ]);
    const firstGroup = groups[0];
    if (!firstGroup) throw new Error("expected groups[0]");
    expect(groupPages(firstGroup, DOC)).toEqual([1, 9]);

    // the restated reading is one point on the trend
    const baseSeries = TIMELINE.series[0];
    const basePoint = baseSeries?.points[0];
    if (!baseSeries || !basePoint) throw new Error("expected series[0].points[0]");
    const series = { ...baseSeries, points: [...baseSeries.points, { ...basePoint, event_id: restated.id }] };
    expect(sparkGeometry(series, seriesTimeDomain([series])!, 100, 40).points).toHaveLength(2);
  });

  it("shares one time domain across events, ends and spans, with day ticks at midnight", () => {
    const domain = timelineDomain(TIMELINE)!;
    expect(domain[0]).toBe(parseWallClock("2026-11-09T18:00:00Z"));
    expect(domain[1]).toBe(parseWallClock("2026-11-12T10:00:00Z")); // the encounter's stated end
    expect(domainPercent("2026-11-09T18:00", domain)).toBe(0);
    expect(dayTicks(domain).map((t) => t.label)).toEqual(["Nov 10", "Nov 11", "Nov 12"]);
  });
});

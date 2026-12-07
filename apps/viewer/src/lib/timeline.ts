import type {
  FlagBasis,
  TimelineCategory,
  TimelineDay,
  TimelineEvent,
  TimelineFlag,
  TimelineResponse,
  TimelineSeries,
  TimePrecision,
} from "../types/contracts";

/** Display order and names for event categories. */
export const CATEGORY_ORDER: TimelineCategory[] = [
  "condition",
  "lab",
  "vital",
  "observation",
  "medication",
  "procedure",
  "encounter",
  "report",
  "immunization",
  "allergy",
  "other",
];

export const CATEGORY_NAMES: Record<TimelineCategory, string> = {
  condition: "Conditions",
  lab: "Labs",
  vital: "Vitals",
  observation: "Observations",
  medication: "Medications",
  procedure: "Procedures",
  encounter: "Encounters",
  report: "Reports",
  immunization: "Immunizations",
  allergy: "Allergies",
  other: "Other",
};

export type SourceFilter = "all" | "run" | "server_only";

export interface TimelineFilter {
  categories: Set<TimelineCategory>;
  query: string;
  source: SourceFilter;
}

const WALL_CLOCK = /^(\d{4})(?:-(\d{2}))?(?:-(\d{2}))?(?:T(\d{2}):(\d{2})(?::(\d{2}))?)?/;
const ZONE = /(Z|[+-]\d{2}:\d{2})$/;
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];

/**
 * The time as written, as a number for placing on an axis. Time zones are NOT applied (the API does not
 * convert them either): "21:00-08:00" and "21:00" land on the same spot. A date sorts at the start of its day.
 */
export function parseWallClock(value: string): number | null {
  const m = WALL_CLOCK.exec(value);
  if (!m) return null;
  const [, y, mo, d, h, mi, s] = m;
  return Date.UTC(
    Number(y),
    mo ? Number(mo) - 1 : 0,
    d ? Number(d) : 1,
    h ? Number(h) : 0,
    mi ? Number(mi) : 0,
    s ? Number(s) : 0,
  );
}

/** Precision of a FHIR date/dateTime string (mirrors the API's rules). */
export function precisionOf(value: string | null): TimePrecision | null {
  if (!value) return null;
  if (/^\d{4}$/.test(value)) return "year";
  if (/^\d{4}-\d{2}$/.test(value)) return "month";
  if (/^\d{4}-\d{2}-\d{2}$/.test(value)) return "date";
  if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/.test(value)) return ZONE.test(value) ? "datetime" : "local_datetime";
  return null;
}

export function formatDayHeading(day: Pick<TimelineDay, "date" | "precision">): string {
  const m = WALL_CLOCK.exec(day.date);
  if (!m) return day.date;
  const [, y, mo, d] = m;
  if (day.precision === "year") return `${y} (year only)`;
  if (day.precision === "month") return `${MONTHS[Number(mo) - 1]} ${y} (month only)`;
  const weekday = WEEKDAYS[new Date(Date.UTC(Number(y), Number(mo) - 1, Number(d))).getUTCDay()];
  return `${weekday}, ${MONTHS[Number(mo) - 1]} ${Number(d)}, ${y}`;
}

export interface EventTime {
  /** "21:00", or "—" when the source gives no time of day. */
  clock: string;
  /** Zone as written ("Z", "-08:00"), or null. */
  zone: string | null;
  /** Explains what the shown time means. */
  title: string;
}

export function formatEventTime(time: string | null, precision: TimePrecision | null): EventTime {
  if (!time || !precision) return { clock: "—", zone: null, title: "No time in the source" };
  if (precision === "datetime" || precision === "local_datetime") {
    const zone = precision === "datetime" ? (ZONE.exec(time)?.[1] ?? null) : null;
    return {
      clock: time.slice(11, 16),
      zone,
      title:
        precision === "datetime"
          ? `${time} (time zone as written; not converted)`
          : `${time} (stated without a time zone)`,
    };
  }
  const what = precision === "date" ? "a date" : `a ${precision}`;
  return { clock: "—", zone: null, title: `${time}: the source gives only ${what}, no time of day` };
}

/** "Mon, Nov 9, 2026 05:02" style label for a point in time (as written). */
export function formatMoment(time: string | null, precision: TimePrecision | null): string {
  if (!time || !precision) return "—";
  if (precision === "year" || precision === "month") {
    return formatDayHeading({ date: time, precision });
  }
  const day = formatDayHeading({ date: time.slice(0, 10), precision: "date" });
  const t = formatEventTime(time, precision);
  return t.clock === "—" ? day : `${day} ${t.clock}${t.zone ? ` ${t.zone}` : ""}`;
}

export function formatValue(event: Pick<TimelineEvent, "value" | "unit">): string | null {
  if (event.value === null || event.value === undefined) return null;
  const v = typeof event.value === "number" ? formatNumber(event.value) : event.value;
  return event.unit ? `${v} ${event.unit}` : v;
}

export function formatNumber(n: number): string {
  return Number.isInteger(n) ? String(n) : String(Number(n.toFixed(3)));
}

/** First page of this run's document the event cites, if any. */
export function citedPage(event: TimelineEvent, documentId: string | null): number | null {
  const c = event.citations.find((x) => x.page !== null && (!documentId || x.document_id === documentId));
  return c?.page ?? null;
}

export function isServerOnly(event: TimelineEvent): boolean {
  return !event.sources.includes("run");
}

export function eventMatches(event: TimelineEvent, filter: TimelineFilter): boolean {
  if (!filter.categories.has(event.category)) return false;
  if (filter.source === "run" && !event.sources.includes("run")) return false;
  if (filter.source === "server_only" && !isServerOnly(event)) return false;
  const q = filter.query.trim().toLowerCase();
  if (!q) return true;
  const hay = [
    event.label,
    event.code?.display,
    event.code?.code,
    event.status,
    formatValue(event),
    ...event.citations.map((c) => c.quote),
  ]
    .filter(Boolean)
    .join(" ")
    .toLowerCase();
  return hay.includes(q);
}

export function filterDays(days: TimelineDay[], filter: TimelineFilter): TimelineDay[] {
  return days
    .map((d) => ({ ...d, events: d.events.filter((e) => eventMatches(e, filter)) }))
    .filter((d) => d.events.length > 0);
}

/** Events per category over dated and undated events (for the filter chips). */
export function categoryCounts(timeline: TimelineResponse): Map<TimelineCategory, number> {
  const counts = new Map<TimelineCategory, number>();
  for (const e of [...timeline.days.flatMap((d) => d.events), ...timeline.undated]) {
    counts.set(e.category, (counts.get(e.category) ?? 0) + 1);
  }
  return counts;
}

export function allEvents(timeline: TimelineResponse): TimelineEvent[] {
  return [...timeline.days.flatMap((d) => d.events), ...timeline.undated, ...timeline.superseded];
}

// --- flags ------------------------------------------------------------------------------------------

const FLAG_SHORT: Record<TimelineFlag, string> = { high: "▲ H", low: "▼ L", abnormal: "◆ A" };
const FLAG_WORD: Record<TimelineFlag, string> = { high: "High", low: "Low", abnormal: "Abnormal" };

/** Icon plus letter (never color alone), and a sentence saying where the flag comes from. */
export function flagText(
  flag: TimelineFlag | null | undefined,
  basis: FlagBasis | null | undefined,
  range?: { text: string | null } | null,
): { short: string; title: string } | null {
  if (!flag) return null;
  const where =
    basis === "printed"
      ? "flag printed on the report"
      : `outside the printed reference range${range?.text ? ` (${range.text})` : ""}; computed, not printed`;
  return { short: FLAG_SHORT[flag], title: `${FLAG_WORD[flag]}: ${where}` };
}

// --- grouping repeated mentions ----------------------------------------------------------------------

/** Mentions of one fact: the same code, value, unit, time and status, cited on one or more pages. */
export interface EventGroup {
  key: string;
  primary: TimelineEvent;
  events: TimelineEvent[];
}

export function factKey(e: TimelineEvent): string {
  const concept = e.code?.code ? `${e.code.system ?? ""}|${e.code.code}` : e.label.trim().toLowerCase();
  return [e.resource_type, concept, e.value ?? "", e.unit ?? "", e.time ?? "", e.status ?? ""].join("§");
}

/**
 * Collapse repeated mentions of the same fact (a chart restates a lab in the ED note and the lab report).
 * Nothing is merged across different values, units, times or statuses; every citation stays reachable.
 */
export function groupEvents(events: TimelineEvent[]): EventGroup[] {
  const groups = new Map<string, EventGroup>();
  for (const e of events) {
    const key = factKey(e);
    const g = groups.get(key);
    if (g) g.events.push(e);
    else groups.set(key, { key, primary: e, events: [e] });
  }
  return [...groups.values()];
}

/** Pages of this run's document cited by any mention in the group, in order. */
export function groupPages(group: EventGroup, documentId: string | null): number[] {
  const pages = new Set<number>();
  for (const e of group.events) {
    for (const c of e.citations) {
      if (c.page !== null && (!documentId || c.document_id === documentId)) pages.add(c.page);
    }
  }
  return [...pages].sort((a, b) => a - b);
}

// --- sparkline geometry --------------------------------------------------------------------------------

export interface SparkPoint {
  x: number;
  y: number;
  value: number;
  time: string;
  timePrecision: TimePrecision;
  eventId: string;
  flag: TimelineFlag | null;
  flagBasis: FlagBasis | null;
  originalValue: number | null;
  originalUnit: string | null;
}

export interface SparkGeometry {
  points: SparkPoint[];
  min: number;
  max: number;
  path: string;
  /** The printed reference range as a y band (top < bottom in SVG units), when the series has one. */
  band: { top: number; bottom: number } | null;
}

/** Time domain of everything dated on the timeline (events, their ends, spans), shared by trends and lanes. */
export function timelineDomain(timeline: TimelineResponse): [number, number] | null {
  const times = [
    ...timeline.days.flatMap((d) => d.events.flatMap((e) => [e.time, e.end])),
    ...timeline.spans.flatMap((s) => [s.start, s.end]),
  ]
    .filter((t): t is string => !!t)
    .map(parseWallClock)
    .filter((t): t is number => t !== null);
  if (times.length === 0) return null;
  return [Math.min(...times), Math.max(...times)];
}

/** Position of a time on a domain, 0-100 (percent). */
export function domainPercent(value: string, domain: [number, number]): number {
  const t = parseWallClock(value);
  if (t === null) return 0;
  const [t0, t1] = domain;
  return t1 === t0 ? 50 : Math.round(((t - t0) / (t1 - t0)) * 1000) / 10;
}

/** Midnights inside the domain, for day ticks on a shared axis. */
export function dayTicks(domain: [number, number]): { at: number; label: string }[] {
  const [t0, t1] = domain;
  const out: { at: number; label: string }[] = [];
  const first = new Date(t0);
  let day = Date.UTC(first.getUTCFullYear(), first.getUTCMonth(), first.getUTCDate());
  if (day < t0) day += 86_400_000;
  for (; day <= t1 && out.length < 60; day += 86_400_000) {
    const d = new Date(day);
    out.push({
      at: t1 === t0 ? 50 : Math.round(((day - t0) / (t1 - t0)) * 1000) / 10,
      label: `${MONTHS[d.getUTCMonth()]} ${d.getUTCDate()}`,
    });
  }
  return out;
}

/** Time domain shared by every trend tile, so tiles line up in time (small multiples share the x scale). */
export function seriesTimeDomain(series: TimelineSeries[]): [number, number] | null {
  const ts = series
    .flatMap((s) => s.points.map((p) => parseWallClock(p.time)))
    .filter((t): t is number => t !== null);
  if (ts.length === 0) return null;
  return [Math.min(...ts), Math.max(...ts)];
}

export function sparkGeometry(
  series: TimelineSeries,
  domain: [number, number],
  width: number,
  height: number,
  pad = 6,
): SparkGeometry {
  const values = series.points.map((p) => p.value);
  const min = Math.min(...values);
  const max = Math.max(...values);
  // The y scale also covers the printed range, so the normal band is always in view beside the values.
  const rr = series.reference_range;
  const bounds = [rr?.low, rr?.high].filter((v): v is number => typeof v === "number");
  const lo = Math.min(min, ...bounds);
  const hi = Math.max(max, ...bounds);
  const [t0, t1] = domain;
  const xOf = (t: number) => (t1 === t0 ? width / 2 : pad + ((t - t0) / (t1 - t0)) * (width - 2 * pad));
  const yOf = (v: number) =>
    hi === lo ? height / 2 : height - pad - ((v - lo) / (hi - lo)) * (height - 2 * pad);
  const points = series.points
    .map((p) => ({ p, t: parseWallClock(p.time) }))
    .filter((x): x is { p: TimelineSeries["points"][number]; t: number } => x.t !== null)
    .sort((a, b) => a.t - b.t)
    // the same reading restated on another page is one point
    .filter((x, i, arr) => {
      const prev = arr[i - 1];
      return !prev || prev.t !== x.t || prev.p.value !== x.p.value;
    })
    .map(({ p, t }) => ({
      x: round(xOf(t)),
      y: round(yOf(p.value)),
      value: p.value,
      time: p.time,
      timePrecision: p.time_precision,
      eventId: p.event_id,
      flag: p.flag ?? null,
      flagBasis: p.flag_basis ?? null,
      originalValue: p.original_value ?? null,
      originalUnit: p.original_unit ?? null,
    }));
  const path = points.map((pt, i) => `${i === 0 ? "M" : "L"}${pt.x},${pt.y}`).join(" ");
  let band: SparkGeometry["band"] = null;
  if (rr && bounds.length > 0) {
    // an open-ended range ("<5", ">60") runs to the edge of the plot
    const top = typeof rr.high === "number" ? yOf(rr.high) : 0;
    const bottom = typeof rr.low === "number" ? yOf(rr.low) : height;
    band = { top: round(Math.min(top, bottom)), bottom: round(Math.max(top, bottom)) };
  }
  return { points, min, max, path, band };
}

function round(n: number): number {
  return Math.round(n * 10) / 10;
}

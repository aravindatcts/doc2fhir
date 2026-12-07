import { useEffect, useMemo, useRef, useState } from "react";
import {
  CATEGORY_NAMES,
  CATEGORY_ORDER,
  categoryCounts,
  eventMatches,
  filterDays,
  flagText,
  formatDayHeading,
  formatEventTime,
  formatMoment,
  formatValue,
  groupEvents,
  groupPages,
  isServerOnly,
  type EventGroup,
  precisionOf,
  timelineDomain,
  type SourceFilter,
  type TimelineFilter,
} from "../lib/timeline";
import type {
  ClinicalSummary,
  ReviewTimelineEvent,
  SupersededTimelineEvent,
  TimelineCategory,
  TimelineEvent,
  TimelineResponse,
  UndatedTimelineEvent,
} from "../types/contracts";
import { ClinicalCoursePanel } from "./ClinicalCoursePanel";
import { LanesPanel } from "./LanesPanel";
import { TrendTile } from "./TrendTile";

interface TimelinePaneProps {
  timeline: TimelineResponse | null;
  loading: boolean;
  error: string | null;
  /** The run's document id: citations into it can be shown on the PDF beside the timeline. */
  documentId: string | null;
  selectedEventId: string | null;
  onSelectEvent: (event: TimelineEvent) => void;
  /** Rebuild the timeline, re-reading the FHIR server (bypasses the server cache). */
  onRefresh: () => void;
  /** "run": this document only; "patient": every completed run for the patient (each document once). */
  scope?: TimelineScope;
  /** Offered only when the run has a patient id. */
  onScopeChange?: (scope: TimelineScope) => void;
  summary?: SummaryState;
  onGenerateSummary?: () => void;
}

export type TimelineScope = "run" | "patient";

export interface SummaryState {
  summary: ClinicalSummary | null;
  loading: boolean;
  error: string | null;
}

const TREND_LIMIT = 8;

const SERVER_STATUS_TEXT: Record<string, string> = {
  ok: "read",
  disabled: "not configured",
  not_queried: "not queried (no patient)",
  patient_not_on_server: "patient not on server",
  unavailable: "unavailable",
};

const REASON_TEXT: Record<string, string> = {
  no_time_in_source: "No date or time in the source",
  same_document_not_in_this_run: "From an earlier extraction of this PDF; not in this run",
  concept_not_in_catalog: "Not in the terminology catalog, so not coded",
  llm_only: "Found by the language model only; not confirmed by the rules",
  dose_not_stated: "No dose stated",
  no_time: "No date or time in the source",
};

const REASON_PREFIX_TEXT: Record<string, string> = {
  unsupported_resource_type: "Unsupported resource type",
  medication_not_administered: "Not documented as given",
  procedure_not_performed: "Not documented as performed",
  status_not_in_source: "Status not stated in the sentence",
  channel_conflict: "The rules and the language model disagree",
};

/** Plain words for a reason code; the code itself is kept (after the words) so it can be looked up. */
export function reasonText(reason: string): string {
  return reason
    .split(";")
    .map((part) => {
      const r = part.trim();
      if (REASON_TEXT[r]) return REASON_TEXT[r];
      const i = r.indexOf(":");
      if (i > 0 && REASON_PREFIX_TEXT[r.slice(0, i)]) return `${REASON_PREFIX_TEXT[r.slice(0, i)]} (${r.slice(i + 1)})`;
      return r;
    })
    .join("; ");
}

export function TimelinePane({
  timeline,
  loading,
  error,
  documentId,
  selectedEventId,
  onSelectEvent,
  onRefresh,
  scope = "run",
  onScopeChange,
  summary,
  onGenerateSummary,
}: TimelinePaneProps) {
  const [categories, setCategories] = useState<Set<TimelineCategory>>(() => new Set(CATEGORY_ORDER));
  const [query, setQuery] = useState("");
  const [source, setSource] = useState<SourceFilter>("all");
  const [showTrends, setShowTrends] = useState(true);
  const [allTrends, setAllTrends] = useState(false);
  const [showLanes, setShowLanes] = useState(true);
  const [showCourse, setShowCourse] = useState(true);
  const filter: TimelineFilter = useMemo(() => ({ categories, query, source }), [categories, query, source]);

  const counts = useMemo(() => (timeline ? categoryCounts(timeline) : new Map()), [timeline]);
  const days = useMemo(() => (timeline ? filterDays(timeline.days, filter) : []), [timeline, filter]);
  const undated = useMemo(
    () => (timeline ? timeline.undated.filter((e) => eventMatches(e, filter)) : []),
    [timeline, filter],
  );
  const review = useMemo(
    () => (timeline ? (timeline.review ?? []).filter((e) => eventMatches(e, filter)) : []),
    [timeline, filter],
  );
  const domain = useMemo(() => (timeline ? timelineDomain(timeline) : null), [timeline]);
  const byId = useMemo(
    () =>
      new Map(
        (timeline
          ? [
              ...timeline.days.flatMap((d) => d.events),
              ...timeline.undated,
              ...timeline.superseded,
              ...(timeline.review ?? []),
            ]
          : []
        ).map((e) => [e.id, e] as const),
      ),
    [timeline],
  );
  const selectById = (id: string) => {
    const ev = byId.get(id);
    if (ev) onSelectEvent(ev);
  };
  const shownCount = days.reduce((n, d) => n + d.events.length, 0) + undated.length;

  const toggleCategory = (c: TimelineCategory) =>
    setCategories((prev) => {
      const next = new Set(prev);
      if (next.has(c)) next.delete(c);
      else next.add(c);
      return next;
    });

  const rowProps = { documentId, selectedEventId, onSelectEvent };

  return (
    <section className="pane timeline-pane" aria-label="Patient timeline" data-testid="timeline-pane">
      <div className="pane-header">
        <span className="pane-title">Patient Timeline</span>
        {onScopeChange && (
          <div className="scope-switch" role="group" aria-label="Timeline scope">
            <button
              type="button"
              className={`chip${scope === "run" ? " is-on" : ""}`}
              aria-pressed={scope === "run"}
              onClick={() => onScopeChange("run")}
            >
              This document
            </button>
            <button
              type="button"
              className={`chip${scope === "patient" ? " is-on" : ""}`}
              aria-pressed={scope === "patient"}
              onClick={() => onScopeChange("patient")}
            >
              All documents for patient
            </button>
          </div>
        )}
        <button
          type="button"
          className="secondary-btn small-btn"
          onClick={onRefresh}
          disabled={loading}
          title="Rebuild the timeline and re-read the FHIR server"
        >
          {loading ? "Loading…" : "Refresh"}
        </button>
      </div>

      <div className="extracted-scroll timeline-scroll">
        {error && (
          <div className="timeline-error" role="alert">
            {error}
          </div>
        )}
        {!timeline && loading && <div className="empty-state">Building the patient timeline…</div>}

        {timeline && (
          <>
            <TimelineHeader timeline={timeline} scope={scope} />

            {summary && onGenerateSummary && (
              <div className="timeline-section">
                <button
                  type="button"
                  className="section-toggle"
                  aria-expanded={showCourse}
                  onClick={() => setShowCourse((s) => !s)}
                >
                  {showCourse ? "▾" : "▸"} Clinical course
                </button>
                {showCourse &&
                  (scope === "run" ? (
                    <ClinicalCoursePanel
                      summary={summary.summary}
                      loading={summary.loading}
                      error={summary.error}
                      eventsById={byId}
                      selectedEventId={selectedEventId}
                      onSelectEvent={onSelectEvent}
                      onGenerate={onGenerateSummary}
                    />
                  ) : (
                    <p className="muted set-aside-note">
                      The clinical course is written per document. Switch to “This document” to see it.
                    </p>
                  ))}
              </div>
            )}

            {timeline.series.length > 0 && domain && (
              <div className="timeline-section">
                <button
                  type="button"
                  className="section-toggle"
                  aria-expanded={showTrends}
                  onClick={() => setShowTrends((s) => !s)}
                >
                  {showTrends ? "▾" : "▸"} Trends ({timeline.series.length})
                </button>
                {showTrends && (
                  <div className="trend-grid" data-testid="trend-grid">
                    {(allTrends ? timeline.series : timeline.series.slice(0, TREND_LIMIT)).map((s) => (
                      <TrendTile
                        key={`${s.key}|${s.unit ?? ""}`}
                        series={s}
                        domain={domain}
                        selectedEventId={selectedEventId}
                        onSelectEvent={selectById}
                      />
                    ))}
                  </div>
                )}
                {showTrends && timeline.series.length > TREND_LIMIT && (
                  <button type="button" className="link-btn" onClick={() => setAllTrends((a) => !a)}>
                    {allTrends ? "Show fewer trends" : `Show all ${timeline.series.length} trends`}
                  </button>
                )}
              </div>
            )}

            {timeline.spans.length > 0 && domain && (
              <div className="timeline-section">
                <button
                  type="button"
                  className="section-toggle"
                  aria-expanded={showLanes}
                  onClick={() => setShowLanes((s) => !s)}
                >
                  {showLanes ? "▾" : "▸"} Lanes ({timeline.spans.length})
                </button>
                {showLanes && (
                  <LanesPanel
                    spans={timeline.spans}
                    domain={domain}
                    selectedEventId={selectedEventId}
                    onSelectEvent={selectById}
                  />
                )}
              </div>
            )}

            <div className="timeline-filters" role="group" aria-label="Timeline filters">
              <div className="chip-row">
                {CATEGORY_ORDER.filter((c) => counts.has(c)).map((c) => (
                  <button
                    key={c}
                    type="button"
                    className={`chip${categories.has(c) ? " is-on" : ""}`}
                    aria-pressed={categories.has(c)}
                    onClick={() => toggleCategory(c)}
                  >
                    {CATEGORY_NAMES[c]} <span className="chip-count">{counts.get(c)}</span>
                  </button>
                ))}
              </div>
              <div className="filter-row">
                <input
                  type="search"
                  aria-label="Filter timeline events"
                  placeholder="Filter events…"
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                />
                <select
                  aria-label="Filter by source"
                  value={source}
                  onChange={(e) => setSource(e.target.value as SourceFilter)}
                >
                  <option value="all">All sources</option>
                  <option value="run">In this run</option>
                  <option value="server_only">FHIR server only</option>
                </select>
                <span className="filter-count" data-testid="timeline-shown-count">
                  {shownCount} events
                </span>
              </div>
            </div>

            {days.length === 0 && undated.length === 0 && (
              <div className="empty-state">No events match the filters.</div>
            )}

            <ol className="timeline-days">
              {days.map((day) => (
                <li key={day.date} className="timeline-day" data-testid={`timeline-day-${day.date}`}>
                  <DayEvents day={day} {...rowProps} />
                </li>
              ))}
            </ol>

            {undated.length > 0 && (
              <SetAside
                title={`Undated (${undated.length})`}
                note="These have no date or time in the source, so they are not placed on a day."
                events={undated}
                testId="timeline-undated"
                defaultOpen
                {...rowProps}
              />
            )}
            {review.length > 0 && (
              <SetAside
                title={`Awaiting review (${review.length})`}
                note={
                  "Found in the document but held back: these are not FHIR and are not on a day, in a trend " +
                  "or in a lane bar. Each shows why it was held."
                }
                events={review}
                testId="timeline-review"
                warn
                {...rowProps}
              />
            )}
            {timeline.superseded.length > 0 && (
              <SetAside
                title={`Superseded on the FHIR server (${timeline.superseded.length})`}
                note={
                  "The FHIR server has these from an earlier extraction of this same PDF. This run is the " +
                  "current reading of the document, so they are not placed on the timeline or in trends."
                }
                events={timeline.superseded}
                testId="timeline-superseded"
                warn
                {...rowProps}
              />
            )}
            {timeline.issues.length > 0 && (
              <details className="timeline-section timeline-issues" data-testid="timeline-issues">
                <summary>Issues ({timeline.issues.length})</summary>
                <ul>
                  {timeline.issues.map((i, idx) => (
                    <li key={`${i.code}-${idx}`}>
                      <code>{i.code}</code> {i.message}
                      {i.resource && <span className="muted"> ({i.resource})</span>}
                    </li>
                  ))}
                </ul>
              </details>
            )}
          </>
        )}
      </div>
    </section>
  );
}

function readAt(iso: string | null | undefined): string | null {
  if (!iso) return null;
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

function TimelineHeader({ timeline, scope }: { timeline: TimelineResponse; scope: TimelineScope }) {
  const p = timeline.patient;
  const server = timeline.sources.fhir_server;
  const runs = timeline.runs ?? [];
  const at = readAt(server.fetched_at);
  return (
    <div className="timeline-header" data-testid="timeline-header">
      <div className="timeline-patient">
        <strong>{p?.name ?? "Unknown patient"}</strong>
        {p?.mrn && <span>MRN {p.mrn}</span>}
        {p?.birth_date && <span>DOB {p.birth_date}</span>}
      </div>
      {timeline.range.start && (
        <div className="timeline-range">
          {formatMoment(timeline.range.start, precisionOf(timeline.range.start))} →{" "}
          {formatMoment(timeline.range.end, precisionOf(timeline.range.end))}
          <span className="muted"> · {timeline.days.length} days</span>
        </div>
      )}
      <div className="source-row">
        <span className="badge" title={runs.map((r) => r.filename ?? r.run_id).join(", ") || undefined}>
          {scope === "patient" ? `${runs.length} ${runs.length === 1 ? "document" : "documents"}` : "This run"} ·{" "}
          {timeline.sources.run.resources} resources
        </span>
        <span
          className={`badge ${server.status === "unavailable" ? "badge-warn" : ""}`}
          title={server.error ?? server.base_url ?? undefined}
          data-testid="timeline-server-status"
        >
          FHIR server · {SERVER_STATUS_TEXT[server.status] ?? server.status}
          {server.status === "ok" && ` · ${server.resources} resources`}
          {server.status === "ok" && at && (server.cached ? ` · cached, read ${at}` : ` · read ${at}`)}
        </span>
        {server.truncated && <span className="badge badge-warn">server results truncated</span>}
      </div>
    </div>
  );
}

interface RowProps {
  documentId: string | null;
  selectedEventId: string | null;
  onSelectEvent: (event: TimelineEvent) => void;
}

function DayEvents({ day, ...rowProps }: RowProps & { day: TimelineResponse["days"][number] }) {
  const groups = useMemo(() => groupEvents(day.events), [day.events]);
  return (
    <>
      <h3 className="day-heading">
        {formatDayHeading(day)}
        <span className="day-count" title={`${day.events.length} mentions`}>
          {groups.length} {groups.length === 1 ? "fact" : "facts"}
        </span>
      </h3>
      <ul className="event-list">
        {groups.map((g, i) => (
          <EventRow
            key={g.key}
            group={g}
            showClock={i === 0 || groups[i - 1].primary.time !== g.primary.time}
            {...rowProps}
          />
        ))}
      </ul>
    </>
  );
}

function EventRow({
  group,
  showClock = true,
  reason,
  documentId,
  selectedEventId,
  onSelectEvent,
}: RowProps & { group: EventGroup; showClock?: boolean; reason?: string }) {
  const ref = useRef<HTMLLIElement>(null);
  const event = group.primary;
  const selected = group.events.some((e) => e.id === selectedEventId);
  useEffect(() => {
    if (selected) ref.current?.scrollIntoView?.({ block: "nearest" });
  }, [selected]);
  const t = formatEventTime(event.time, event.time_precision);
  const value = formatValue(event);
  const pages = groupPages(group, documentId);
  const status = event.status && event.status !== "final" ? event.status : null;
  const mentions = group.events.length;
  const flag = flagText(event.flag, event.flag_basis, event.reference_range);
  return (
    <li
      ref={ref}
      className={`event-row${selected ? " is-selected" : ""}`}
      data-testid={`timeline-event-${event.id}`}
    >
      <button
        type="button"
        className="event-main"
        onClick={() => onSelectEvent(event)}
        aria-expanded={selected}
      >
        <span className="event-time" title={t.title}>
          {showClock ? t.clock : ""}
          {showClock && t.zone && <span className="event-zone">{t.zone}</span>}
        </span>
        <span className="badge badge-kind">{event.category}</span>
        <span className="event-label">{event.label}</span>
        {value && <span className="event-value">{value}</span>}
        {flag && (
          <span
            className={`event-flag flag-${event.flag}${event.flag_basis === "range" ? " is-computed" : ""}`}
            title={flag.title}
            data-testid="event-flag"
          >
            {flag.short}
            {event.flag_basis === "range" && <span className="visually-hidden"> (outside printed range)</span>}
          </span>
        )}
        {status && <span className="event-status">{status}</span>}
        <span className="event-badges">
          {mentions > 1 && (
            <span
              className="badge"
              title={`${mentions} mentions of the same fact (same code, value, unit and time)`}
            >
              ×{mentions}
            </span>
          )}
          {pages.map((p) => (
            <span key={p} className="badge badge-page">
              p.{p}
            </span>
          ))}
          {group.events.every(isServerOnly) && <span className="badge badge-server">FHIR server</span>}
          {group.events.every((e) => !e.cited) && (
            <span className="badge badge-warn" title="No page citation: cannot be traced to a document">
              uncited
            </span>
          )}
        </span>
      </button>
      {reason && <div className="event-reason">{reasonText(reason)}</div>}
      {selected && <EventDetail group={group} documentId={documentId} />}
    </li>
  );
}

function EventDetail({ group, documentId }: { group: EventGroup; documentId: string | null }) {
  const event = group.primary;
  const t = formatEventTime(event.time, event.time_precision);
  const citations = group.events.flatMap((e) => e.citations);
  return (
    <dl className="event-detail" data-testid="timeline-event-detail">
      <dt>Time</dt>
      <dd>
        {formatMoment(event.time, event.time_precision)}
        {event.end && <> → {event.end}</>}
        <div className="muted">
          {t.title}
          {event.time_field && ` · from ${event.time_field}`}
          {event.time_source && ` · derived from: ${event.time_source}`}
        </div>
      </dd>
      {event.code && (
        <>
          <dt>Code</dt>
          <dd>
            <code>{event.code.code}</code> {event.code.display}
            <div className="muted">{event.code.system}</div>
          </dd>
        </>
      )}
      {(event.reference_range || event.interpretation) && (
        <>
          <dt>Range</dt>
          <dd>
            {event.reference_range?.text ?? "—"}
            {event.interpretation && <span className="muted"> · printed flag “{event.interpretation}”</span>}
            {event.flag_basis === "range" && (
              <div className="muted">Flag computed: the value is outside the range printed for this test.</div>
            )}
          </dd>
        </>
      )}
      <dt>{group.events.length > 1 ? "Resources" : "Resource"}</dt>
      <dd>
        {group.events.map((e) => (
          <div key={e.id}>
            <code>{e.id}</code>
            <span className="muted">
              {" "}
              {e.sources.map((s) => (s === "run" ? "this run" : "FHIR server")).join(" + ")}
              {e.finding_id && ` · finding ${e.finding_id}`}
            </span>
          </div>
        ))}
      </dd>
      <dt>Evidence</dt>
      <dd>
        {citations.length === 0 ? (
          <span className="muted">No page citation on this resource.</span>
        ) : (
          <ul className="citation-list">
            {citations.map((c, i) => (
              <li key={i}>
                <span className="badge badge-page">p.{c.page ?? "?"}</span> “{c.quote}”
                <span className="muted">
                  {" "}
                  {c.channel} · {c.grounding_status}
                  {documentId && c.document_id && c.document_id !== documentId && " · another document"}
                </span>
              </li>
            ))}
          </ul>
        )}
      </dd>
    </dl>
  );
}

function SetAside({
  title,
  note,
  events,
  testId,
  defaultOpen = false,
  warn = false,
  ...rowProps
}: RowProps & {
  title: string;
  note: string;
  events: (UndatedTimelineEvent | SupersededTimelineEvent | ReviewTimelineEvent)[];
  testId: string;
  defaultOpen?: boolean;
  warn?: boolean;
}) {
  return (
    <details className={`timeline-section${warn ? " is-warn" : ""}`} open={defaultOpen} data-testid={testId}>
      <summary>{title}</summary>
      <p className="muted set-aside-note">{note}</p>
      <ul className="event-list">
        {groupEvents(events).map((g) => (
          <EventRow
            key={g.key}
            group={g}
            reason={(g.primary as UndatedTimelineEvent | SupersededTimelineEvent).reason}
            {...rowProps}
          />
        ))}
      </ul>
    </details>
  );
}

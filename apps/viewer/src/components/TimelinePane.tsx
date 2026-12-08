import { useMemo, useState } from "react";
import { SofaChartPanel } from "../features/sofa/components/SofaChartPanel";
import type { SofaState } from "../features/sofa/hooks/useSofa";
import { DayEvents, SetAside } from "../features/timeline/components/TimelineEventRow";
import { reasonText, SERVER_STATUS_TEXT } from "../features/timeline/model/reasonLabels";
import {
  CATEGORY_NAMES,
  CATEGORY_ORDER,
  categoryCounts,
  eventMatches,
  filterDays,
  formatMoment,
  precisionOf,
  timelineDomain,
  type SourceFilter,
  type TimelineFilter,
} from "../lib/timeline";
import type {
  ClinicalSummary,
  TimelineCategory,
  TimelineEvent,
  TimelineResponse,
} from "../types/contracts";
import { ClinicalCoursePanel } from "./ClinicalCoursePanel";
import { LanesPanel } from "./LanesPanel";
import { TrendTile } from "./TrendTile";

export { reasonText };

function parseSourceFilter(raw: string): SourceFilter {
  if (raw === "run" || raw === "server_only") return raw;
  return "all";
}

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
  sofa?: SofaState;
}

export type TimelineScope = "run" | "patient";

export interface SummaryState {
  summary: ClinicalSummary | null;
  loading: boolean;
  error: string | null;
}

const TREND_LIMIT = 8;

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
  sofa,
}: TimelinePaneProps) {
  const [categories, setCategories] = useState<Set<TimelineCategory>>(() => new Set(CATEGORY_ORDER));
  const [query, setQuery] = useState("");
  const [source, setSource] = useState<SourceFilter>("all");
  const [showSofa, setShowSofa] = useState(false);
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

            {sofa && (
              <div className="timeline-section" data-testid="sofa-section">
                <button
                  type="button"
                  className="section-toggle"
                  aria-expanded={showSofa}
                  onClick={() => setShowSofa((s) => !s)}
                >
                  {showSofa ? "▾" : "▸"} Daily SOFA Score
                  {sofa.report && sofa.report.max_total_score !== null && (
                    <span className="sofa-toggle-badge">
                      Peak {sofa.report.max_total_score}/24
                    </span>
                  )}
                  {sofa.report?.any_sepsis3_alert && (
                    <span className="sofa-toggle-badge is-alert">Sepsis-3 Δ ≥ 2</span>
                  )}
                </button>
                {showSofa && (
                  <SofaChartPanel
                    sofa={sofa}
                    selectedEventId={selectedEventId}
                    onSelectResourceId={selectById}
                    onSelectDay={(date) => {
                      const el = document.querySelector(`[data-testid="timeline-day-${date}"]`);
                      if (el && typeof el.scrollIntoView === "function") {
                        el.scrollIntoView({ behavior: "smooth", block: "nearest" });
                      }
                    }}
                  />
                )}
              </div>
            )}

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
                        eventsById={byId}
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
                  id="timeline-event-filter"
                  name="timeline-event-filter"
                  type="search"
                  aria-label="Filter timeline events"
                  placeholder="Filter events…"
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                />
                <select
                  id="timeline-source-filter"
                  name="timeline-source-filter"
                  aria-label="Filter by source"
                  value={source}
                  onChange={(e) => setSource(parseSourceFilter(e.target.value))}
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

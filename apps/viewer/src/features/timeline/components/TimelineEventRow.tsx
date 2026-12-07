import { useEffect, useMemo, useRef } from "react";
import {
  flagText,
  formatDayHeading,
  formatEventTime,
  formatMoment,
  formatValue,
  groupEvents,
  groupPages,
  isServerOnly,
  type EventGroup,
} from "../../../lib/timeline";
import type {
  ReviewTimelineEvent,
  SupersededTimelineEvent,
  TimelineEvent,
  TimelineResponse,
  UndatedTimelineEvent,
} from "../../../types/contracts";
import { reasonText } from "../model/reasonLabels";

export interface TimelineRowProps {
  documentId: string | null;
  selectedEventId: string | null;
  onSelectEvent: (event: TimelineEvent) => void;
}

function extractReason(event: TimelineEvent): string | undefined {
  if ("reason" in event && typeof event.reason === "string") {
    return event.reason;
  }
  return undefined;
}

export function DayEvents({
  day,
  ...rowProps
}: TimelineRowProps & { day: TimelineResponse["days"][number] }) {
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
        {groups.map((g, i) => {
          const prev = i > 0 ? groups[i - 1] : undefined;
          return (
            <EventRow
              key={g.key}
              group={g}
              showClock={!prev || prev.primary.time !== g.primary.time}
              {...rowProps}
            />
          );
        })}
      </ul>
    </>
  );
}

export function EventRow({
  group,
  showClock = true,
  reason,
  documentId,
  selectedEventId,
  onSelectEvent,
}: TimelineRowProps & { group: EventGroup; showClock?: boolean; reason?: string }) {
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
            {event.flag_basis === "range" && (
              <span className="visually-hidden"> (outside printed range)</span>
            )}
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
            {event.interpretation && (
              <span className="muted"> · printed flag “{event.interpretation}”</span>
            )}
            {event.flag_basis === "range" && (
              <div className="muted">
                Flag computed: the value is outside the range printed for this test.
              </div>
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

export function SetAside({
  title,
  note,
  events,
  testId,
  defaultOpen = false,
  warn = false,
  ...rowProps
}: TimelineRowProps & {
  title: string;
  note: string;
  events: (UndatedTimelineEvent | SupersededTimelineEvent | ReviewTimelineEvent)[];
  testId: string;
  defaultOpen?: boolean;
  warn?: boolean;
}) {
  return (
    <details
      className={`timeline-section${warn ? " is-warn" : ""}`}
      open={defaultOpen}
      data-testid={testId}
    >
      <summary>{title}</summary>
      <p className="muted set-aside-note">{note}</p>
      <ul className="event-list">
        {groupEvents(events).map((g) => (
          <EventRow key={g.key} group={g} reason={extractReason(g.primary)} {...rowProps} />
        ))}
      </ul>
    </details>
  );
}

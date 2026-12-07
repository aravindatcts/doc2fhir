import { useState } from "react";
import { dayTicks, domainPercent, formatMoment } from "../lib/timeline";
import type { TimelineSpan } from "../types/contracts";

const LANE_TITLES: Record<TimelineSpan["kind"], string> = {
  location: "Location",
  medication: "Medications",
  condition: "Problems",
  review: "Awaiting review (not FHIR)",
};
const LANE_ORDER: TimelineSpan["kind"][] = ["location", "medication", "condition", "review"];

interface LanesPanelProps {
  spans: TimelineSpan[];
  domain: [number, number];
  selectedEventId: string | null;
  onSelectEvent: (eventId: string) => void;
}

/**
 * Lanes on a shared time axis. A mention span (conditions, medications) runs from the first to the last dated
 * mention: when the chart documents it, not when it was active. A stated period (a location stay) ends only
 * where the source states an end; otherwise the bar runs to the edge and says "end not stated". Review rows
 * (findings held back for review) have marks only, drawn as dashed diamonds: they are not FHIR and not a
 * stretch of time.
 */
export function LanesPanel({ spans, domain, selectedEventId, onSelectEvent }: LanesPanelProps) {
  const [hover, setHover] = useState<{ spanKey: string; text: string } | null>(null);
  const ticks = dayTicks(domain);
  return (
    <div className="lanes" data-testid="lanes-panel">
      <div className="lane-row lane-axis" aria-hidden="true">
        <span />
        <div className="lane-track">
          {ticks.map((t) => (
            <span key={t.at} className="lane-day" style={{ left: `${t.at}%` }}>
              {t.label}
            </span>
          ))}
        </div>
      </div>
      {LANE_ORDER.filter((k) => spans.some((s) => s.kind === k)).map((kind) => (
        <div key={kind} className={`lane-group${kind === "review" ? " is-review" : ""}`}>
          <div className="lane-group-title">{LANE_TITLES[kind]}</div>
          {spans
            .filter((s) => s.kind === kind)
            .map((s) => (
              <LaneRow
                key={s.key}
                span={s}
                domain={domain}
                ticks={ticks}
                selectedEventId={selectedEventId}
                hoverText={hover?.spanKey === s.key ? hover.text : null}
                onHover={(text) => setHover(text ? { spanKey: s.key, text } : null)}
                onSelectEvent={onSelectEvent}
              />
            ))}
        </div>
      ))}
    </div>
  );
}

function spanSummary(s: TimelineSpan): string {
  const first = formatMoment(s.start, s.start_precision);
  if (s.basis === "marks") return `${s.count} held for review`;
  if (s.basis === "stated_period") {
    return s.end_stated && s.end
      ? `${first} → ${formatMoment(s.end, s.end_precision)}`
      : `from ${first} (end not stated)`;
  }
  const what = s.kind === "medication" ? "administration" : "mention";
  const n = `${s.count} ${what}${s.count === 1 ? "" : "s"}`;
  if (!s.end || s.end === s.start) return `${n}, ${first}`;
  return `${n}, documented ${first} → ${formatMoment(s.end, s.end_precision)}`;
}

function LaneRow({
  span,
  domain,
  ticks,
  selectedEventId,
  hoverText,
  onHover,
  onSelectEvent,
}: {
  span: TimelineSpan;
  domain: [number, number];
  ticks: { at: number }[];
  selectedEventId: string | null;
  hoverText: string | null;
  onHover: (text: string | null) => void;
  onSelectEvent: (eventId: string) => void;
}) {
  const left = domainPercent(span.start, domain);
  const openEnd = span.basis === "stated_period" && !span.end_stated;
  const right = openEnd ? 100 : span.end ? domainPercent(span.end, domain) : left;
  const marksOnly = span.basis === "marks";
  const status = span.status && !["confirmed/active", "completed", "in-progress"].includes(span.status);
  const summary = spanSummary(span);
  return (
    <div className="lane-row" data-testid={`lane-${span.key}`}>
      <div className="lane-label" title={span.code?.display ?? span.label}>
        <span className="lane-name">{span.label}</span>
        {status && <span className="lane-status">{span.status}</span>}
        <span className="lane-meta">{hoverText ?? summary}</span>
      </div>
      <div className="lane-track" role="group" aria-label={`${span.label}: ${summary}`}>
        {ticks.map((t) => (
          <span key={t.at} className="lane-gridline" style={{ left: `${t.at}%` }} />
        ))}
        {!marksOnly && (
          <span
            className={`lane-bar${openEnd ? " is-open" : ""}`}
            style={{ left: `${left}%`, width: `${Math.max(right - left, 0)}%` }}
          />
        )}
        {span.marks.map((m) => {
          const text = `${formatMoment(m.time, m.time_precision)}`;
          return (
            <button
              key={m.event_id}
              type="button"
              className={`lane-mark${marksOnly ? " is-review" : ""}${m.event_id === selectedEventId ? " is-selected" : ""}${
                m.time_precision === "datetime" || m.time_precision === "local_datetime" ? "" : " is-hollow"
              }`}
              style={{ left: `${domainPercent(m.time, domain)}%` }}
              aria-label={`${span.label}${marksOnly ? " (awaiting review)" : ""}, ${text}`}
              onMouseEnter={() => onHover(text)}
              onMouseLeave={() => onHover(null)}
              onFocus={() => onHover(text)}
              onBlur={() => onHover(null)}
              onClick={() => onSelectEvent(m.event_id)}
            />
          );
        })}
      </div>
    </div>
  );
}

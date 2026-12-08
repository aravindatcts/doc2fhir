import { formatNumber } from "../lib/timeline";
import type { TimelineEvent, TimelineSeries } from "../types/contracts";

interface KeyClinicalSignalsRowProps {
  series: TimelineSeries[];
  eventsById: ReadonlyMap<string, TimelineEvent>;
  onSelectEvent: (event: TimelineEvent) => void;
  onViewAllTrends: () => void;
}

const PRIORITY_KEYWORDS = ["lactate", "creatinine", "hemoglobin", "platelet", "bilirubin", "leukocyte", "wbc"];

function shortLabel(raw: string): string {
  const head = raw.split("[")[0]?.trim() ?? raw;
  return head.replace(/\.total$/i, ", total");
}

function signalPriority(s: TimelineSeries): number {
  const last = s.points[s.points.length - 1];
  const lower = s.label.toLowerCase();
  const kwIdx = PRIORITY_KEYWORDS.findIndex((kw) => lower.includes(kw));
  const isAbnormal = last?.flag === "high" || last?.flag === "low" || last?.flag === "abnormal";
  let score = 0;
  if (kwIdx >= 0) score += 100 - kwIdx * 10;
  if (isAbnormal) score += 40;
  if (s.reference_range) score += 20;
  return score;
}

function signalSubtitle(s: TimelineSeries): { text: string; tone: "ok" | "warn" | "error" | "muted" } {
  const last = s.points[s.points.length - 1];
  if (!last) return { text: "No readings", tone: "muted" };
  const rr = s.reference_range;
  const maxVal = Math.max(...s.points.map((p) => p.value));

  if (last.flag === "high") {
    if (rr?.high != null) {
      const diff = formatNumber(Math.max(0, last.value - rr.high));
      return { text: `↑ High · ${diff} above limit`, tone: "error" };
    }
    return { text: "↑ High", tone: "error" };
  }
  if (last.flag === "low") {
    if (rr?.low != null && rr?.high != null) {
      return { text: `↓ Low · Ref ${rr.low}–${rr.high}`, tone: "warn" };
    }
    return { text: "↓ Low", tone: "warn" };
  }
  if (rr && maxVal > (rr.high ?? Infinity) && last.value <= (rr.high ?? Infinity)) {
    return { text: `Down from ${formatNumber(maxVal)} · Normal`, tone: "ok" };
  }
  if (rr?.low != null && rr?.high != null) {
    return { text: `Within range · Ref ${rr.low}–${rr.high}`, tone: "ok" };
  }
  return { text: `${s.points.length} ${s.points.length === 1 ? "value" : "values"}`, tone: "muted" };
}

export function KeyClinicalSignalsRow({
  series,
  eventsById,
  onSelectEvent,
  onViewAllTrends,
}: KeyClinicalSignalsRowProps) {
  if (series.length === 0) return null;

  const picked = [...series]
    .sort((a, b) => signalPriority(b) - signalPriority(a))
    .slice(0, 3);

  return (
    <div className="signals-section" data-testid="key-clinical-signals">
      <div className="signals-head">
        <h2 className="m3-headline-md">Key Clinical Signals</h2>
        <button type="button" className="m3-link-btn" onClick={onViewAllTrends}>
          View all {series.length} trends →
        </button>
      </div>

      <div className="signals-grid">
        {picked.map((s) => {
          const last = s.points[s.points.length - 1];
          if (!last) return null;
          const ev = eventsById.get(last.event_id);
          const page = ev?.citations.find((c) => c.page !== null)?.page ?? null;
          const sub = signalSubtitle(s);

          return (
            <button
              key={`${s.key}|${s.unit ?? ""}`}
              type="button"
              className="signal-card"
              onClick={() => {
                if (ev) onSelectEvent(ev);
              }}
              data-testid={`signal-card-${s.key}`}
            >
              <div className="signal-card-head">
                <span className="m3-title-md">{shortLabel(s.label)}</span>
                {page !== null && (
                  <span className="m3-mono-sm m3-primary-text tabular-nums">p.{page}</span>
                )}
              </div>
              <div className="signal-card-value">
                <span className="signal-number tabular-nums">{formatNumber(last.value)}</span>
                {s.unit && <span className="m3-body-sm m3-muted">{s.unit}</span>}
              </div>
              <span className={`signal-sub signal-tone-${sub.tone}`}>{sub.text}</span>
            </button>
          );
        })}
      </div>
    </div>
  );
}

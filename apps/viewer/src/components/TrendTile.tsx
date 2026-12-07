import { useMemo, useState } from "react";
import { flagText, formatMoment, formatNumber, sparkGeometry, type SparkPoint } from "../lib/timeline";
import type { ReferenceRange, TimelineEvent, TimelineSeries } from "../types/contracts";

const WIDTH = 168;
const HEIGHT = 40;

interface TrendTileProps {
  series: TimelineSeries;
  eventsById: ReadonlyMap<string, TimelineEvent>;
  /** Shared time domain so every tile places the same moment at the same x. */
  domain: [number, number];
  selectedEventId: string | null;
  onSelectEvent: (eventId: string) => void;
}

function usableRange(
  range: ReferenceRange | null | undefined,
  unit: string | null,
  unitCode?: string | null,
) {
  if (!range || (range.unit && range.unit !== unit && range.unit !== unitCode)) return null;
  if (range.low === null && range.high === null) return null;
  if ((range.low !== null && !Number.isFinite(range.low)) || (range.high !== null && !Number.isFinite(range.high))) {
    return null;
  }
  if (range.low !== null && range.high !== null && range.low > range.high) return null;
  return range;
}

function rangeLabel(range: ReferenceRange, unit: string | null) {
  const suffix = unit ? ` ${unit}` : "";
  if (range.low === null) return `Reference upper limit ${range.high}${suffix}`;
  if (range.high === null) return `Reference lower limit ${range.low}${suffix}`;
  return `Reference range ${range.low}–${range.high}${suffix}`;
}

function comparison(
  point: SparkPoint,
  event: TimelineEvent | undefined,
  seriesUnit: string | null,
  shared: ReferenceRange | null,
) {
  const unit = point.originalValue === null ? seriesUnit : point.originalUnit ?? event?.unit ?? null;
  const value = point.originalValue ?? point.value;
  const range = event?.reference_range
    ? usableRange(event.reference_range, unit, event.unit_code)
    : (point.originalValue === null ? shared : null);
  if (!range) return null;
  let deviation = "Within reference range";
  const low = range.low !== null && value < range.low ? range.low - value : null;
  const high = range.high !== null && value > range.high ? value - range.high : null;
  const distance = low ?? high;
  if (distance !== null) {
    const amount = formatNumber(distance);
    const direction = low !== null ? "below lower limit" : "above upper limit";
    deviation = `${amount === "0" ? "<0.001" : amount}${unit ? ` ${unit}` : ""} ${direction}`;
  } else if (value === range.low || value === range.high) {
    deviation = "At reference limit";
  }
  return { label: rangeLabel(range, unit), deviation };
}

/**
 * Trend with documented reference limits and the distance from the applicable limit in the reported unit.
 */
export function TrendTile({ series, eventsById, domain, selectedEventId, onSelectEvent }: TrendTileProps) {
  const native = series.points.find((point) => point.original_value == null);
  const unitCode = native ? eventsById.get(native.event_id)?.unit_code : null;
  const rr = usableRange(series.reference_range, series.unit, unitCode);
  const geo = useMemo(
    () => sparkGeometry({ ...series, reference_range: rr }, domain, WIDTH, HEIGHT),
    [series, domain, rr],
  );
  const [inspection, setInspection] = useState<{ index: number; keyboard: boolean } | null>(null);
  const hover = inspection?.index ?? null;
  const last = geo.points[geo.points.length - 1];
  if (!last) return null;
  const unit = series.unit ? ` ${series.unit}` : "";
  const active = hover !== null ? geo.points[hover] : null;
  const selectedIdx = geo.points.findIndex((p) => p.eventId === selectedEventId);
  const lastEvent = eventsById.get(last.eventId);
  const lastComparison = comparison(last, lastEvent, series.unit, rr);
  const current = geo.points[selectedIdx] ?? last;
  const currentEvent = eventsById.get(current.eventId);
  const currentComparison = current === last ? lastComparison : comparison(current, currentEvent, series.unit, rr);
  const activeEvent = active ? eventsById.get(active.eventId) : undefined;
  const activeComparison = active ? comparison(active, activeEvent, series.unit, rr) : null;
  const activeReference = activeComparison
    ? `${activeComparison.label}. ${activeComparison.deviation}`
    : activeEvent?.resource_type === "Observation" ? "Reference range unavailable" : "";
  const sharedLabel = rr ? rangeLabel(rr, series.unit) : null;
  const currentLabel = currentComparison?.label ?? (currentEvent?.resource_type === "Observation" ? "Reference range unavailable" : null);
  const lastFlag = flagText(last.flag, last.flagBasis, lastEvent?.reference_range ?? rr);
  const activeFlag = active ? flagText(active.flag, active.flagBasis, activeEvent?.reference_range ?? rr) : null;
  const converted = series.converted_from ?? [];

  const nearest = (clientX: number, rect: DOMRect) => {
    const x = ((clientX - rect.left) / rect.width) * WIDTH;
    let best = 0;
    geo.points.forEach((p, i) => {
      const bestPt = geo.points[best];
      if (bestPt && Math.abs(p.x - x) < Math.abs(bestPt.x - x)) best = i;
    });
    return best;
  };

  const summary =
    `${series.label}: ${geo.points.length} values` +
    (geo.points.length > 1 ? ` from ${formatNumber(geo.min)} to ${formatNumber(geo.max)}${unit}` : "") +
    `; latest ${formatNumber(last.value)}${unit} at ${formatMoment(last.time, last.timePrecision)}` +
    (lastFlag ? ` (${lastFlag.title})` : "") +
    (lastComparison ? `; ${lastComparison.label}; ${lastComparison.deviation}` : "") +
    ". Use left and right arrows to inspect results.";

  return (
    <div className="trend-tile" data-testid={`trend-${series.key}-${series.unit ?? ""}`}>
      <div className="trend-head">
        <span className="trend-label" title={`${series.label} (${series.key})`}>
          {series.label}
        </span>
        <span className="trend-latest" title="Latest value">
          {formatNumber(last.value)}
          <span className="trend-unit">{unit}</span>
          {lastFlag && (
            <span className={`trend-flag flag-${last.flag}`} title={lastFlag.title} data-testid="trend-flag">
              {lastFlag.short}
              {last.flagBasis === "range" && <span className="flag-basis">*</span>}
            </span>
          )}
        </span>
      </div>
      {sharedLabel && <div className="trend-reference">{sharedLabel}</div>}
      <div className="trend-plot">
        <svg
          viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
          width={WIDTH}
          height={HEIGHT}
          role="img"
          aria-label={summary}
          tabIndex={0}
          onMouseMove={(e) => setInspection({
            index: nearest(e.clientX, e.currentTarget.getBoundingClientRect()),
            keyboard: false,
          })}
          onMouseLeave={() => setInspection((prev) => prev?.keyboard ? prev : null)}
          onClick={(e) => {
            const i = nearest(e.clientX, e.currentTarget.getBoundingClientRect());
            const pt = geo.points[i];
            if (pt) onSelectEvent(pt.eventId);
          }}
          onKeyDown={(e) => {
            const cur = hover ?? (selectedIdx >= 0 ? selectedIdx : geo.points.length - 1);
            if (e.key === "ArrowLeft") setInspection({ index: Math.max(0, cur - 1), keyboard: true });
            else if (e.key === "ArrowRight") setInspection({ index: Math.min(geo.points.length - 1, cur + 1), keyboard: true });
            else if (e.key === "Enter" || e.key === " ") {
              e.preventDefault();
              const pt = geo.points[cur];
              if (pt) onSelectEvent(pt.eventId);
            } else return;
            e.preventDefault();
          }}
          onBlur={() => setInspection(null)}
        >
          {geo.band && rr && (
            <g>
              <title>{rr.text || sharedLabel}</title>
              <rect
                className="trend-band"
                data-testid="trend-band"
                x={0}
                y={geo.band.top}
                width={WIDTH}
                height={Math.max(geo.band.bottom - geo.band.top, 1)}
              />
              {rr.high !== null && <line className="trend-boundary" x1={0} x2={WIDTH} y1={geo.band.top} y2={geo.band.top} />}
              {rr.low !== null && <line className="trend-boundary" x1={0} x2={WIDTH} y1={geo.band.bottom} y2={geo.band.bottom} />}
            </g>
          )}
          {active && <line className="trend-crosshair" x1={active.x} x2={active.x} y1={0} y2={HEIGHT} />}
          {geo.points.length > 1 && <path className="trend-line" d={geo.path} />}
          {geo.points.map((p, i) => {
            const shown =
              i === geo.points.length - 1 ||
              i === hover ||
              i === selectedIdx ||
              geo.points.length === 1 ||
              p.flag !== null;
            if (!shown) return null;
            // A date without a time of day is drawn hollow: its place within the day is not known.
            const hollow = p.timePrecision !== "datetime" && p.timePrecision !== "local_datetime";
            return (
              <circle
                key={p.eventId}
                className={`trend-dot${hollow ? " is-hollow" : ""}${i === selectedIdx ? " is-selected" : ""}${
                  p.flag ? " is-flagged" : ""
                }`}
                cx={p.x}
                cy={p.y}
                r={4}
              />
            );
          })}
        </svg>
        {active && (
          <div className="trend-tooltip" role="tooltip">
            <strong>
              {formatNumber(active.value)}
              {unit}
            </strong>
            <span>{formatMoment(active.time, active.timePrecision)}</span>
            {activeComparison && <>
              <span>{activeComparison.label}</span>
              <span>{activeComparison.deviation}</span>
            </>}
            {activeFlag && <span>{activeFlag.title}</span>}
            {active.originalValue !== null && (
              <span>
                as written: {formatNumber(active.originalValue)} {active.originalUnit ?? ""}
              </span>
            )}
          </div>
        )}
      </div>
      <span className="visually-hidden" role="status">
        {inspection?.keyboard && active &&
          `${formatMoment(active.time, active.timePrecision)}. ${formatNumber(active.value)}${unit}. ${activeReference}`}
      </span>
      {currentLabel && currentLabel !== sharedLabel && <div className="trend-reference">{currentLabel}</div>}
      {currentComparison && (
        <div className="trend-deviation">{current === last ? "Latest" : "Selected"} · {currentComparison.deviation}</div>
      )}
      <div className="trend-range">
        {geo.points.length} {geo.points.length === 1 ? "value" : "values"}
        {geo.points.length > 1 && ` · ${formatNumber(geo.min)}–${formatNumber(geo.max)}`}
        {converted.length > 0 && (
          <span
            className="trend-converted"
            title={`Some values were written in ${converted.join(", ")} and converted exactly; hover a point for the value as written`}
          >
            {" "}
            · converted from {converted.join(", ")}
          </span>
        )}
      </div>
    </div>
  );
}

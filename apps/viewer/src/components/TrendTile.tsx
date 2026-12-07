import { useMemo, useState } from "react";
import { flagText, formatMoment, formatNumber, sparkGeometry } from "../lib/timeline";
import type { TimelineSeries } from "../types/contracts";

const WIDTH = 168;
const HEIGHT = 40;

interface TrendTileProps {
  series: TimelineSeries;
  /** Shared time domain so every tile places the same moment at the same x. */
  domain: [number, number];
  selectedEventId: string | null;
  onSelectEvent: (eventId: string) => void;
}

/**
 * Stat tile: latest value, range, and a sparkline (one series, so no legend; the title names it). When the lab
 * report prints a reference range, the normal band is shaded behind the line, and flagged values carry an
 * icon and letter (▲ H / ▼ L), never color alone.
 */
export function TrendTile({ series, domain, selectedEventId, onSelectEvent }: TrendTileProps) {
  const geo = useMemo(() => sparkGeometry(series, domain, WIDTH, HEIGHT), [series, domain]);
  const [hover, setHover] = useState<number | null>(null);
  const last = geo.points[geo.points.length - 1];
  if (!last) return null;
  const unit = series.unit ? ` ${series.unit}` : "";
  const active = hover !== null ? geo.points[hover] : null;
  const selectedIdx = geo.points.findIndex((p) => p.eventId === selectedEventId);
  const rr = series.reference_range ?? null;
  const lastFlag = flagText(last.flag, last.flagBasis, rr);
  const activeFlag = active ? flagText(active.flag, active.flagBasis, rr) : null;
  const converted = series.converted_from ?? [];

  const nearest = (clientX: number, rect: DOMRect) => {
    const x = ((clientX - rect.left) / rect.width) * WIDTH;
    let best = 0;
    geo.points.forEach((p, i) => {
      if (Math.abs(p.x - x) < Math.abs(geo.points[best].x - x)) best = i;
    });
    return best;
  };

  const summary =
    `${series.label}: ${geo.points.length} values` +
    (geo.points.length > 1 ? ` from ${formatNumber(geo.min)} to ${formatNumber(geo.max)}${unit}` : "") +
    `; latest ${formatNumber(last.value)}${unit} at ${formatMoment(last.time, last.timePrecision)}` +
    (lastFlag ? ` (${lastFlag.title})` : "") +
    (rr?.text ? `; printed reference range ${rr.text}` : "");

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
      <div className="trend-plot">
        <svg
          viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
          width={WIDTH}
          height={HEIGHT}
          role="img"
          aria-label={summary}
          tabIndex={0}
          onMouseMove={(e) => setHover(nearest(e.clientX, e.currentTarget.getBoundingClientRect()))}
          onMouseLeave={() => setHover(null)}
          onClick={(e) => {
            const i = nearest(e.clientX, e.currentTarget.getBoundingClientRect());
            onSelectEvent(geo.points[i].eventId);
          }}
          onKeyDown={(e) => {
            const cur = hover ?? geo.points.length - 1;
            if (e.key === "ArrowLeft") setHover(Math.max(0, cur - 1));
            else if (e.key === "ArrowRight") setHover(Math.min(geo.points.length - 1, cur + 1));
            else if (e.key === "Enter" || e.key === " ") {
              e.preventDefault();
              onSelectEvent(geo.points[cur].eventId);
            } else return;
            e.preventDefault();
          }}
          onBlur={() => setHover(null)}
        >
          {geo.band && (
            <rect
              className="trend-band"
              data-testid="trend-band"
              x={0}
              y={geo.band.top}
              width={WIDTH}
              height={Math.max(geo.band.bottom - geo.band.top, 1)}
            >
              <title>{`Printed reference range ${rr?.text ?? ""}`}</title>
            </rect>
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
          <div
            className="trend-tooltip"
            role="tooltip"
            style={{ left: `${Math.min(Math.max(active.x, 40), WIDTH - 40)}px` }}
          >
            <strong>
              {formatNumber(active.value)}
              {unit}
            </strong>
            <span>{formatMoment(active.time, active.timePrecision)}</span>
            {activeFlag && <span>{activeFlag.title}</span>}
            {active.originalValue !== null && (
              <span>
                as written: {formatNumber(active.originalValue)} {active.originalUnit ?? ""}
              </span>
            )}
          </div>
        )}
      </div>
      <div className="trend-range">
        {geo.points.length} {geo.points.length === 1 ? "value" : "values"}
        {geo.points.length > 1 && ` · ${formatNumber(geo.min)}–${formatNumber(geo.max)}`}
        {rr?.text && <span title="Reference range as printed on the lab report"> · ref {rr.text}</span>}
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

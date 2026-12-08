import { useEffect, useMemo, useState } from "react";
import type { DailySofa, SofaApiSource, SofaBaselineMode, SofaGuideline } from "../../../types/contracts";
import type { SofaState } from "../hooks/useSofa";
import { SofaDayBreakdown } from "./SofaDayBreakdown";

interface SofaChartPanelProps {
  sofa: SofaState;
  selectedEventId: string | null;
  onSelectResourceId?: (resourceId: string) => void;
  onSelectDay?: (date: string) => void;
}

const SVG_W = 640;
const SVG_H = 196;
const PAD_L = 36;
const PAD_R = 24;
const PAD_T = 22;
const PAD_B = 42;
const PLOT_W = SVG_W - PAD_L - PAD_R;
const PLOT_H = SVG_H - PAD_T - PAD_B;
const MAX_SCORE = 24;
const Y_TICKS = [0, 6, 12, 18, 24] as const;

function xFor(index: number, count: number): number {
  if (count <= 1) return PAD_L + PLOT_W / 2;
  return PAD_L + (index / (count - 1)) * PLOT_W;
}

function yFor(score: number): number {
  const clamped = Math.max(0, Math.min(MAX_SCORE, score));
  return PAD_T + (1 - clamped / MAX_SCORE) * PLOT_H;
}

function shortDate(isoDate: string): string {
  return isoDate.length === 10 ? isoDate.slice(5) : isoDate;
}

function serverStatusLabel(status: string, count: number): string {
  switch (status) {
    case "ok":
      return `FHIR server: ${count} res`;
    case "disabled":
      return "FHIR server: off";
    case "patient_not_on_server":
      return "FHIR server: patient not found";
    case "unavailable":
      return "FHIR server: unreachable";
    default:
      return `FHIR server: ${status}`;
  }
}

export function SofaChartPanel({
  sofa,
  selectedEventId,
  onSelectResourceId,
  onSelectDay,
}: SofaChartPanelProps) {
  const { report, loading, error } = sofa;
  const days: DailySofa[] = useMemo(() => report?.days ?? [], [report]);
  const [selectedDate, setSelectedDate] = useState<string | null>(null);

  useEffect(() => {
    if (days.length === 0) {
      setSelectedDate(null);
      return;
    }
    const stillPresent = selectedDate !== null && days.some((d) => d.date === selectedDate);
    if (!stillPresent) {
      const latest = days[days.length - 1];
      setSelectedDate(latest ? latest.date : null);
    }
  }, [days, selectedDate]);

  const selectedIndex = Math.max(
    0,
    days.findIndex((d) => d.date === selectedDate),
  );
  const selectedDay = days[selectedIndex] ?? null;
  const latestDay = days[days.length - 1] ?? null;

  const selectIndex = (idx: number) => {
    const target = days[idx];
    if (!target) return;
    setSelectedDate(target.date);
    onSelectDay?.(target.date);
  };

  const globalIssues = (report?.issues ?? []).filter((i) => i.date === null);

  const guidelineOptions: Array<{ value: SofaGuideline; label: string }> = [
    { value: "sofa-1996-sepsis3", label: "SOFA-1 (Sepsis-3)" },
    { value: "sofa-2-2025", label: "SOFA-2 (2025)" },
  ];
  const sourceOptions: Array<{ value: SofaApiSource; label: string }> = [
    { value: "combined", label: "Combined" },
    { value: "server", label: "FHIR Server" },
  ];
  const baselineOptions: Array<{ value: SofaBaselineMode; label: string }> = [
    { value: "first_day", label: "First day" },
    { value: "zero", label: "Zero (0)" },
  ];

  const chartAriaLabel =
    days.length === 0
      ? "Daily SOFA score chart: no scored days."
      : `Daily SOFA trajectory across ${days.length} days (${days[0]?.date ?? ""} to ${
          latestDay?.date ?? ""
        }), peak score ${report?.max_total_score ?? 0} of 24` +
        (report?.any_sepsis3_alert ? ", Sepsis-3 delta >= 2 alert present" : "") +
        ". Use left and right arrow keys to inspect days.";

  const polylinePoints = days
    .map((d, idx) => `${xFor(idx, days.length).toFixed(1)},${yFor(d.total_score).toFixed(1)}`)
    .join(" ");

  return (
    <div className="sofa-panel m3-card" data-testid="sofa-chart-panel">
      <div className="sofa-card-head">
        <div className="sofa-card-titles">
          <div className="sofa-card-title-row">
            <h2 className="m3-headline-md">Daily SOFA Score</h2>
            <span className="m3-badge m3-badge-primary">
              {sofa.guideline === "sofa-2-2025" ? "SOFA-2 (2025)" : "SOFA-1 (Sepsis-3)"}
            </span>
          </div>
          <p className="m3-body-sm m3-muted tabular-nums">
            Source: {sofa.source === "server" ? "FHIR Server" : "Combined"} · Baseline:{" "}
            {sofa.baseline === "zero" ? "Zero (0)" : "First day"}
            {sofa.assumeRoomAirFio2 ? " · Room-air FiO₂" : ""}
            {sofa.guideline === "sofa-1996-sepsis3" && sofa.allowSpo2Fallback ? " · SpO₂ fallback" : ""}
          </p>
        </div>

        {report && (
          <div className="sofa-card-kpis">
            <div className="sofa-kpi-col">
              <span className="m3-label-sm m3-muted">Peak Score</span>
              <span
                className={`sofa-kpi-big tabular-nums${
                  report.any_sepsis3_alert ? " is-alert" : ""
                }`}
              >
                {report.max_total_score !== null ? `${report.max_total_score} / 24` : "—"}
              </span>
            </div>
            <span className="sofa-kpi-divider" aria-hidden="true" />
            <div className="sofa-kpi-col">
              <span className="m3-label-sm m3-muted">
                Latest{latestDay ? ` (${shortDate(latestDay.date)})` : ""}
              </span>
              <span className="sofa-kpi-big tabular-nums">
                {latestDay ? `${latestDay.total_score} / 24` : "—"}
              </span>
            </div>
          </div>
        )}
      </div>

      <div className="sofa-controls">
        <div className="sofa-control-group" role="group" aria-label="SOFA clinical guideline">
          <span className="sofa-control-label">Guideline</span>
          {guidelineOptions.map((opt) => (
            <button
              key={opt.value}
              type="button"
              className={`chip${sofa.guideline === opt.value ? " is-on" : ""}`}
              aria-pressed={sofa.guideline === opt.value}
              onClick={() => sofa.setGuideline(opt.value)}
            >
              {opt.label}
            </button>
          ))}
        </div>

        <div className="sofa-control-group" role="group" aria-label="SOFA data source">
          <span className="sofa-control-label">Source</span>
          {sourceOptions.map((opt) => (
            <button
              key={opt.value}
              type="button"
              className={`chip${sofa.source === opt.value ? " is-on" : ""}`}
              aria-pressed={sofa.source === opt.value}
              onClick={() => sofa.setSource(opt.value)}
            >
              {opt.label}
            </button>
          ))}
        </div>

        <div className="sofa-control-group" role="group" aria-label="Sepsis-3 baseline">
          <span className="sofa-control-label">Baseline</span>
          {baselineOptions.map((opt) => (
            <button
              key={opt.value}
              type="button"
              className={`chip${sofa.baseline === opt.value ? " is-on" : ""}`}
              aria-pressed={sofa.baseline === opt.value}
              onClick={() => sofa.setBaseline(opt.value)}
            >
              {opt.label}
            </button>
          ))}
        </div>

        <div className="sofa-control-group" role="group" aria-label="Respiration scoring options">
          <button
            type="button"
            className={`chip${sofa.assumeRoomAirFio2 ? " is-on" : ""}`}
            aria-pressed={sofa.assumeRoomAirFio2}
            onClick={() => sofa.setAssumeRoomAirFio2(!sofa.assumeRoomAirFio2)}
            title="Assume FiO2 = 0.21 when PaO2 or SpO2 is present without documented FiO2 (always flagged)"
          >
            Room-air FiO₂
          </button>
          {sofa.guideline === "sofa-1996-sepsis3" && (
            <button
              type="button"
              className={`chip${sofa.allowSpo2Fallback ? " is-on" : ""}`}
              aria-pressed={sofa.allowSpo2Fallback}
              onClick={() => sofa.setAllowSpo2Fallback(!sofa.allowSpo2Fallback)}
              title="Allow SpO2/FiO2 fallback when PaO2/FiO2 is absent under SOFA-1 (always flagged)"
            >
              SpO₂ fallback
            </button>
          )}
        </div>
      </div>

      {error && (
        <div className="timeline-error" role="alert" data-testid="sofa-error">
          {error}
        </div>
      )}

      {loading && !report && <div className="sofa-empty">Computing daily SOFA scores…</div>}

      {report && (
        <>
          <div className="sofa-summary-strip">
            <span className="sofa-kpi">
              <strong>Latest:</strong>{" "}
              {latestDay ? `${latestDay.total_score} / 24 (${latestDay.date})` : "—"}
            </span>
            <span className="sofa-kpi">
              <strong>Peak:</strong>{" "}
              {report.max_total_score !== null ? `${report.max_total_score} / 24` : "—"}
            </span>
            <span className="sofa-kpi">
              <strong>Baseline:</strong>{" "}
              {report.baseline_score !== null ? `${report.baseline_score}` : "—"} (
              {report.baseline_mode === "zero" ? "0" : "first day"})
            </span>
            <span className="sofa-kpi sofa-kpi-muted">
              {serverStatusLabel(report.fhir_server.status, report.fhir_server.resources)}
            </span>
            {report.any_sepsis3_alert && (
              <span className="sofa-pill sofa-pill-alert" data-testid="sofa-sepsis3-alert">
                Sepsis-3 Alert (Δ ≥ 2)
              </span>
            )}
            {loading && <span className="sofa-kpi sofa-kpi-muted">Updating…</span>}
          </div>

          {days.length === 0 ? (
            <div className="sofa-empty" data-testid="sofa-empty">
              No dated SOFA organ observations found in this {report.source_mode} view.
            </div>
          ) : (
            <div className="sofa-chart-wrap">
              <svg
                className="sofa-chart-svg"
                viewBox={`0 0 ${SVG_W} ${SVG_H}`}
                role="img"
                aria-label={chartAriaLabel}
                tabIndex={0}
                data-testid="sofa-chart-svg"
                onKeyDown={(e) => {
                  if (days.length === 0) return;
                  if (e.key === "ArrowLeft") {
                    e.preventDefault();
                    selectIndex(Math.max(0, selectedIndex - 1));
                  } else if (e.key === "ArrowRight") {
                    e.preventDefault();
                    selectIndex(Math.min(days.length - 1, selectedIndex + 1));
                  } else if (e.key === "Home") {
                    e.preventDefault();
                    selectIndex(0);
                  } else if (e.key === "End") {
                    e.preventDefault();
                    selectIndex(days.length - 1);
                  }
                }}
              >
                {/* Horizontal gridlines & y-axis labels (0..24) */}
                {Y_TICKS.map((tick) => {
                  const y = yFor(tick);
                  return (
                    <g key={tick}>
                      <line
                        x1={PAD_L}
                        x2={SVG_W - PAD_R}
                        y1={y}
                        y2={y}
                        className="sofa-grid-line"
                      />
                      <text x={PAD_L - 8} y={y + 4} textAnchor="end" className="sofa-axis-label">
                        {tick}
                      </text>
                    </g>
                  );
                })}

                {/* Baseline + Sepsis-3 delta >= 2 threshold reference */}
                {report.baseline_score !== null && report.baseline_score + 2 <= MAX_SCORE && (
                  <g>
                    <line
                      x1={PAD_L}
                      x2={SVG_W - PAD_R}
                      y1={yFor(report.baseline_score + 2)}
                      y2={yFor(report.baseline_score + 2)}
                      className="sofa-threshold-line"
                    />
                    <text
                      x={PAD_L + 4}
                      y={Math.max(14, yFor(report.baseline_score + 2) - 4)}
                      textAnchor="start"
                      className="sofa-threshold-label"
                    >
                      Sepsis-3 (Δ ≥ 2)
                    </text>
                  </g>
                )}

                {/* Uncertainty whiskers (min..max possible total) for partial-data days */}
                {days.map((d, idx) => {
                  if (!d.partial_data) return null;
                  const x = xFor(idx, days.length);
                  return (
                    <g key={`range-${d.date}`} className="sofa-range-bar">
                      <line
                        x1={x}
                        x2={x}
                        y1={yFor(d.max_possible_total)}
                        y2={yFor(d.min_possible_total)}
                      />
                      <line
                        x1={x - 4}
                        x2={x + 4}
                        y1={yFor(d.max_possible_total)}
                        y2={yFor(d.max_possible_total)}
                      />
                    </g>
                  );
                })}

                {/* Daily trajectory line */}
                {days.length > 1 && (
                  <polyline points={polylinePoints} fill="none" className="sofa-trajectory-line" />
                )}

                {/* Interactive day points */}
                {days.map((d, idx) => {
                  const cx = xFor(idx, days.length);
                  const cy = yFor(d.total_score);
                  const isSelected = selectedDay?.date === d.date;
                  const isLast = idx === days.length - 1;
                  const labelX = d.partial_data ? (isLast ? cx - 12 : cx + 12) : cx;
                  const labelY = d.partial_data ? cy + 4 : Math.max(12, cy - 11);
                  const labelAnchor = d.partial_data ? (isLast ? "end" : "start") : "middle";
                  return (
                    <g
                      key={d.date}
                      className={`sofa-point${isSelected ? " is-selected" : ""}${
                        d.sepsis3_alert ? " is-alert" : ""
                      }${d.partial_data ? " is-partial" : ""}`}
                      onClick={() => selectIndex(idx)}
                      data-testid={`sofa-point-${d.date}`}
                    >
                      {isSelected && <circle cx={cx} cy={cy} r={10} className="sofa-point-ring" />}
                      {d.sepsis3_alert && (
                        <circle cx={cx} cy={cy} r={8} className="sofa-point-alert-ring" />
                      )}
                      <circle cx={cx} cy={cy} r={5.5} className="sofa-point-dot" />
                      <text
                        x={labelX}
                        y={labelY}
                        textAnchor={labelAnchor}
                        className="sofa-point-score"
                      >
                        {d.total_score}
                      </text>
                      <text x={cx} y={SVG_H - 20} textAnchor="middle" className="sofa-axis-label">
                        {shortDate(d.date)}
                      </text>
                      <text x={cx} y={SVG_H - 6} textAnchor="middle" className="sofa-axis-sublabel">
                        {d.measured_domains}/6
                      </text>
                    </g>
                  );
                })}
              </svg>

              <div className="sofa-chart-legend">
                <span>
                  <span className="sofa-legend-dot sofa-legend-solid" /> Complete (6/6)
                </span>
                <span>
                  <span className="sofa-legend-dot sofa-legend-hollow" /> Partial (&lt;6/6; whisker = possible range)
                </span>
                <span>
                  <span className="sofa-legend-dot sofa-legend-alert" /> Sepsis-3 alert (Δ ≥ 2)
                </span>
              </div>
            </div>
          )}

          {selectedDay && (
            <SofaDayBreakdown
              day={selectedDay}
              guideline={report.guideline}
              issues={report.issues}
              selectedEventId={selectedEventId}
              onSelectResourceId={onSelectResourceId}
            />
          )}

          {globalIssues.length > 0 && (
            <details className="sofa-global-issues">
              <summary>
                {globalIssues.length} data-quality {globalIssues.length === 1 ? "note" : "notes"}
              </summary>
              <ul className="sofa-issue-list">
                {globalIssues.map((issue, idx) => (
                  <li key={`${issue.code}-${idx}`} className={`sofa-issue sofa-issue-${issue.severity}`}>
                    <strong>{issue.severity.toUpperCase()}:</strong> {issue.message}
                  </li>
                ))}
              </ul>
            </details>
          )}

          <p className="sofa-notice">{report.notice}</p>
        </>
      )}
    </div>
  );
}

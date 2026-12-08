import {
  SOFA_ORGAN_ORDER,
  type DailySofa,
  type OrganScore,
  type SofaEvidence,
  type SofaGuideline,
  type SofaIssue,
} from "../../../types/contracts";

interface SofaDayBreakdownProps {
  day: DailySofa;
  guideline: SofaGuideline;
  issues: SofaIssue[];
  selectedEventId: string | null;
  onSelectResourceId?: (resourceId: string) => void;
}

function formatEvidenceValue(ev: SofaEvidence): string {
  const raw =
    ev.value !== null && ev.value !== undefined
      ? `${ev.value}${ev.unit ? ` ${ev.unit}` : ""}`
      : ev.normalized_value !== null
        ? `${ev.normalized_value}${ev.normalized_unit ? ` ${ev.normalized_unit}` : ""}`
        : ev.metric;
  const label = ev.metric.replaceAll("_", " ").replaceAll(":", " ");
  return `${label}: ${raw}`;
}

function scoreToneClass(organ: OrganScore): string {
  if (organ.score === null) return "sofa-score-missing";
  if (organ.score === 0) return "sofa-score-0";
  if (organ.score === 1) return "sofa-score-1";
  if (organ.score === 2) return "sofa-score-2";
  if (organ.score === 3) return "sofa-score-3";
  return "sofa-score-4";
}

function statusLabel(organ: OrganScore): string {
  if (organ.score !== null) return String(organ.score);
  if (organ.status === "insufficient_data") return "Insufficient data";
  return "Not measured";
}

export function SofaDayBreakdown({
  day,
  guideline,
  issues,
  selectedEventId,
  onSelectResourceId,
}: SofaDayBreakdownProps) {
  const dayIssues = issues.filter((item) => item.date === day.date);

  return (
    <div className="sofa-breakdown" data-testid={`sofa-breakdown-${day.date}`}>
      <div className="sofa-breakdown-head">
        <div className="sofa-breakdown-title">
          <strong>{day.date}</strong>
          <span className="sofa-total-pill" data-testid="sofa-day-total">
            SOFA {day.total_score} / 24
          </span>
          {day.partial_data && (
            <span
              className="sofa-pill sofa-pill-warn"
              title="Unmeasured organs contribute 0 to total_score; range shows possible score if missing organs were 0..4"
            >
              {day.measured_domains}/6 organs · Range {day.min_possible_total}–{day.max_possible_total}
            </span>
          )}
          {!day.partial_data && (
            <span className="sofa-pill sofa-pill-ok">{day.measured_domains}/6 organs</span>
          )}
          {day.delta_from_baseline !== null && (
            <span className={`sofa-pill${day.sepsis3_alert ? " sofa-pill-alert" : ""}`}>
              Δ {day.delta_from_baseline >= 0 ? `+${day.delta_from_baseline}` : day.delta_from_baseline}
              {day.sepsis3_alert ? " · Sepsis-3 alert" : ""}
            </span>
          )}
        </div>
        <span className="sofa-guideline-tag">
          {guideline === "sofa-2-2025" ? "SOFA-2 (2025)" : "SOFA-1 (Sepsis-3)"}
        </span>
      </div>

      <table className="sofa-organ-table" aria-label={`Organ subscores for ${day.date}`}>
        <thead>
          <tr>
            <th scope="col">Organ system</th>
            <th scope="col">Subscore</th>
            <th scope="col">Driving clinical evidence</th>
          </tr>
        </thead>
        <tbody>
          {SOFA_ORGAN_ORDER.map((key) => {
            const organ = day.organs[key];
            if (!organ) return null;
            return (
              <tr key={key} data-testid={`sofa-organ-row-${key}`}>
                <td className="sofa-organ-name">
                  <span>{organ.display_name}</span>
                  {organ.capped_no_resp_support && (
                    <span className="sofa-subnote">Capped at 2 (no documented resp. support)</span>
                  )}
                  {organ.note && <span className="sofa-subnote">{organ.note}</span>}
                </td>
                <td>
                  <span className={`sofa-score-badge ${scoreToneClass(organ)}`}>
                    {statusLabel(organ)}
                  </span>
                </td>
                <td>
                  {organ.evidence.length === 0 ? (
                    <span className="muted">—</span>
                  ) : (
                    <div className="sofa-evidence-list">
                      {organ.evidence.map((ev, idx) => {
                        const isSelected = selectedEventId === ev.resource_id;
                        const firstPage = ev.citations.find((c) => c.page !== null)?.page ?? null;
                        const label = formatEvidenceValue(ev);
                        return (
                          <button
                            key={`${ev.resource_id}-${ev.metric}-${idx}`}
                            type="button"
                            className={`sofa-evidence-chip${isSelected ? " is-selected" : ""}`}
                            onClick={() => onSelectResourceId?.(ev.resource_id)}
                            title={`${ev.resource_id}${ev.timestamp ? ` · ${ev.timestamp}` : ""} (${ev.source})`}
                            data-testid={`sofa-evidence-${ev.resource_id}`}
                          >
                            <span>{label}</span>
                            {ev.derived && <span className="sofa-chip-meta">derived</span>}
                            {ev.source === "fhir_server" && (
                              <span className="sofa-chip-meta">FHIR</span>
                            )}
                            {firstPage !== null && (
                              <span className="sofa-chip-meta">p.{firstPage}</span>
                            )}
                          </button>
                        );
                      })}
                    </div>
                  )}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>

      {dayIssues.length > 0 && (
        <ul className="sofa-issue-list" aria-label={`Scoring notes for ${day.date}`}>
          {dayIssues.map((issue, idx) => (
            <li key={`${issue.code}-${idx}`} className={`sofa-issue sofa-issue-${issue.severity}`}>
              <strong>{issue.severity.toUpperCase()}:</strong> {issue.message}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

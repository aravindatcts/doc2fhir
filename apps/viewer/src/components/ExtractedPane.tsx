import { useState, type ReactNode } from "react";
import type { Finding, Issue, PatientContext } from "../types/contracts";
import { findFindingsForSelectedText } from "../lib/highlighting";

interface ExtractedPaneProps {
  patient?: PatientContext | null;
  isPatientSelected?: boolean;
  onSelectPatient?: () => void;
  findings: Finding[];
  issues: Issue[];
  activePage: number;
  selectedFindingIds: Set<string>;
  searchMatchedFindingIds: Set<string>;
  onSelectFindings: (findings: Finding[]) => void;
  review?: ReactNode;
}

export function ExtractedPane({
  patient,
  isPatientSelected = false,
  onSelectPatient,
  findings,
  issues,
  activePage,
  selectedFindingIds,
  searchMatchedFindingIds,
  onSelectFindings,
  review,
}: ExtractedPaneProps) {
  const [showAllPages, setShowAllPages] = useState(false);

  const visibleFindings = showAllPages
    ? findings
    : findings.filter((f) => f.citations.some((c) => c.page === activePage));

  const pageIssues = issues.filter(
    (i) => i.page === activePage && i.severity !== "info",
  );

  const handleMouseUp = () => {
    const sel = window.getSelection()?.toString().trim() ?? "";
    if (sel.length < 2) return;
    const matched = findFindingsForSelectedText(
      sel,
      visibleFindings.length > 0 ? visibleFindings : findings,
      showAllPages ? undefined : activePage,
    );
    if (matched.length > 0) {
      onSelectFindings(matched);
    }
  };

  return (
    <section
      className="pane extracted-pane"
      aria-label="Extracted Information"
      onMouseUp={handleMouseUp}
    >
      <div className="pane-header">
        <span className="pane-title">
          Extracted Information ({visibleFindings.length}
          {showAllPages ? " total" : ` on page ${activePage}`})
        </span>
        <label className="toggle-label" htmlFor="extracted-all-pages">
          <input
            id="extracted-all-pages"
            name="extracted-all-pages"
            type="checkbox"
            checked={showAllPages}
            onChange={(e) => setShowAllPages(e.target.checked)}
          />
          All pages
        </label>
      </div>

      <div className="extracted-scroll">
        {review}
        {patient && (
          <div
            className={`patient-card ${isPatientSelected ? "is-selected" : ""}`}
            data-testid="patient-info-card"
            role="button"
            tabIndex={0}
            aria-pressed={isPatientSelected}
            onClick={() => onSelectPatient?.()}
            onKeyDown={(e) => {
              if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                onSelectPatient?.();
              }
            }}
          >
            <div className="patient-card-title">Patient Information</div>
            <div className="patient-grid">
              <div>
                <span className="patient-field-label">Name</span>
                <strong>{patient.name || "Unknown"}</strong>
              </div>
              <div>
                <span className="patient-field-label">MRN</span>
                <strong>{patient.mrn || "—"}</strong>
              </div>
              <div>
                <span className="patient-field-label">DOB</span>
                <strong>{patient.birth_date || "—"}</strong>
              </div>
            </div>
          </div>
        )}

        {findings.length === 0 ? (
          <div className="empty-state">
            Extracted labs, vitals, diagnoses, and citations will appear here.
          </div>
        ) : visibleFindings.length === 0 ? (
          <div className="empty-state">No extracted findings on page {activePage}.</div>
        ) : (
          <ul className="finding-list">
            {visibleFindings.map((f) => {
              const isSelected = selectedFindingIds.has(f.finding_id);
              const isSearchHit = searchMatchedFindingIds.has(f.finding_id);
              const primaryQuote = f.citations[0]?.quote ?? "";
              const pageNum = f.citations[0]?.page ?? activePage;
              return (
                <li
                  key={f.finding_id}
                  data-finding-id={f.finding_id}
                  data-testid={`finding-card-${f.finding_id}`}
                  role="button"
                  tabIndex={0}
                  aria-pressed={isSelected}
                  className={[
                    "finding-card",
                    isSelected ? "is-selected" : "",
                    isSearchHit ? "is-search-hit" : "",
                  ]
                    .filter(Boolean)
                    .join(" ")}
                  onClick={() => onSelectFindings([f])}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" || e.key === " ") {
                      e.preventDefault();
                      onSelectFindings([f]);
                    }
                  }}
                >
                  <div className="finding-row-top">
                    <span className="finding-label">
                      {f.label}
                      {f.value_text ? `: ${f.value_text}` : ""}
                      {f.unit ? ` ${f.unit}` : ""}
                    </span>
                    <div className="badge-row">
                      <span className={`badge badge-${f.status}`}>{f.status}</span>
                      <span className="badge badge-kind">{f.kind}</span>
                      {showAllPages && <span className="badge badge-page">p.{pageNum}</span>}
                    </div>
                  </div>
                  <div className="finding-quote">“{primaryQuote}”</div>
                  <div className="finding-meta">
                    {f.code && (
                      <span>
                        {f.code.code}
                        {f.code.display ? ` (${f.code.display})` : ""}
                      </span>
                    )}
                    {f.effective_time && <span>Time: {f.effective_time}</span>}
                    <span>{f.reconciliation_status}</span>
                    {f.status_reason && <span className="reason-tag">{f.status_reason}</span>}
                  </div>
                </li>
              );
            })}
          </ul>
        )}

        {pageIssues.length > 0 && (
          <div className="issues-section">
            <h4>Page {activePage} Flags / Warnings ({pageIssues.length})</h4>
            <ul>
              {pageIssues.map((issue, idx) => (
                <li key={`${issue.code}-${idx}`} className={`issue-item issue-${issue.severity}`}>
                  <strong>{issue.code}</strong>: {issue.message}
                </li>
              ))}
            </ul>
          </div>
        )}
      </div>
    </section>
  );
}

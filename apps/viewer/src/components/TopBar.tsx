import {
  ArrowBackIcon,
  DocumentIcon,
  RefreshIcon,
  SearchIcon,
} from "../shared/ui/Icons";
import type { RunStatus } from "../types/contracts";

export type WorkspaceView = "decision" | "timeline" | "fhir" | "extracted";

interface TopBarProps {
  filename: string | null;
  runStatus: RunStatus | null;
  statusMessage: string | null;
  searchQuery: string;
  matchCount: number;
  activeMatchIndex: number;
  view: WorkspaceView;
  timelineAvailable: boolean;
  fhirCount?: number;
  heldCount?: number;
  refreshing?: boolean;
  onViewChange: (view: WorkspaceView) => void;
  onBackToDashboard: () => void;
  onSearchChange: (q: string) => void;
  onPrevMatch: () => void;
  onNextMatch: () => void;
  onRefresh?: () => void;
}

const WORKSPACE_TABS: readonly { id: WorkspaceView; label: string; requiresCompleted: boolean }[] = [
  { id: "decision", label: "Clinical Decision", requiresCompleted: true },
  { id: "timeline", label: "Trends & Timeline", requiresCompleted: true },
  { id: "fhir", label: "FHIR R4 Data", requiresCompleted: false },
  { id: "extracted", label: "Extracted", requiresCompleted: false },
];

export function TopBar({
  filename,
  runStatus,
  statusMessage,
  searchQuery,
  matchCount,
  activeMatchIndex,
  view,
  timelineAvailable,
  fhirCount = 0,
  heldCount = 0,
  refreshing = false,
  onViewChange,
  onBackToDashboard,
  onSearchChange,
  onPrevMatch,
  onNextMatch,
  onRefresh,
}: TopBarProps) {
  const handleTabKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
    const enabled = WORKSPACE_TABS.filter((t) => !t.requiresCompleted || timelineAvailable);
    const cur = enabled.findIndex((t) => t.id === view);
    if (cur < 0) return;
    e.preventDefault();
    const step = e.key === "ArrowRight" ? 1 : -1;
    const next = enabled[(cur + step + enabled.length) % enabled.length];
    if (next) onViewChange(next.id);
  };

  return (
    <header className="top-bar">
      <div className="top-bar-inner">
        <div className="top-bar-brand">
          <button
            type="button"
            className="pill-btn"
            onClick={onBackToDashboard}
          >
            <ArrowBackIcon />
            <span>Dashboard</span>
          </button>

          <div className="brand-inline">
            <strong className="brand-wordmark">doc2fhir</strong>
            {filename && (
              <span className="doc-pill" title={filename}>
                <DocumentIcon className="doc-pill-icon" />
                <span className="doc-pill-name">{filename}</span>
              </span>
            )}
          </div>
        </div>

        <div className="top-bar-center">
          <div
            className="seg-track"
            role="tablist"
            aria-label="Workspace sections"
            onKeyDown={handleTabKeyDown}
          >
            {WORKSPACE_TABS.map((t) => {
              const disabled = t.requiresCompleted && !timelineAvailable;
              const isActive = view === t.id;
              return (
                <button
                  key={t.id}
                  type="button"
                  role="tab"
                  id={`tab-${t.id}`}
                  aria-selected={isActive}
                  tabIndex={isActive ? 0 : -1}
                  disabled={disabled}
                  title={disabled ? "Available once extraction has completed" : undefined}
                  className={`seg-tab${isActive ? " is-active" : ""}`}
                  onClick={() => onViewChange(t.id)}
                >
                  <span>{t.label}</span>
                  {t.id === "fhir" && fhirCount > 0 && (
                    <span className="seg-count">{fhirCount}</span>
                  )}
                  {t.id === "extracted" && heldCount > 0 && (
                    <span className="seg-count is-warn" title={`${heldCount} awaiting review`}>
                      {heldCount}
                    </span>
                  )}
                </button>
              );
            })}
          </div>
        </div>

        <div className="top-bar-actions">
          <div className="search-group">
            <SearchIcon className="search-icon" />
            <input
              id="workspace-search"
              name="workspace-search"
              type="search"
              aria-label="Search PDF and clinical findings"
              placeholder="Search PDF & findings…"
              value={searchQuery}
              onChange={(e) => onSearchChange(e.target.value)}
            />
            {searchQuery.trim() && (
              <div className="search-nav">
                <span className="match-count" data-testid="search-match-count">
                  {matchCount === 0 ? "0" : `${activeMatchIndex + 1}/${matchCount}`}
                </span>
                <button
                  type="button"
                  disabled={matchCount === 0}
                  onClick={onPrevMatch}
                  aria-label="Previous match"
                >
                  ↑
                </button>
                <button
                  type="button"
                  disabled={matchCount === 0}
                  onClick={onNextMatch}
                  aria-label="Next match"
                >
                  ↓
                </button>
                <button
                  type="button"
                  onClick={() => onSearchChange("")}
                  aria-label="Clear search"
                >
                  ✕
                </button>
              </div>
            )}
          </div>

          {onRefresh && (
            <button
              type="button"
              className={`icon-circle-btn${refreshing ? " is-spinning" : ""}`}
              onClick={onRefresh}
              disabled={refreshing}
              aria-label="Refresh clinical data"
              title="Refresh timeline, SOFA, and FHIR server data"
            >
              <RefreshIcon />
            </button>
          )}
        </div>
      </div>

      {statusMessage && (
        <div
          className={`status-pill status-${runStatus ?? "idle"}`}
          role="status"
          data-testid="run-status-banner"
        >
          {statusMessage}
        </div>
      )}
    </header>
  );
}

import type { RunStatus } from "../types/contracts";

export type WorkspaceView = "document" | "timeline";

interface TopBarProps {
  filename: string | null;
  runStatus: RunStatus | null;
  statusMessage: string | null;
  searchQuery: string;
  matchCount: number;
  activeMatchIndex: number;
  view: WorkspaceView;
  timelineAvailable: boolean;
  onViewChange: (view: WorkspaceView) => void;
  onBackToDashboard: () => void;
  onSearchChange: (q: string) => void;
  onPrevMatch: () => void;
  onNextMatch: () => void;
}

export function TopBar({
  filename,
  runStatus,
  statusMessage,
  searchQuery,
  matchCount,
  activeMatchIndex,
  view,
  timelineAvailable,
  onViewChange,
  onBackToDashboard,
  onSearchChange,
  onPrevMatch,
  onNextMatch,
}: TopBarProps) {
  return (
    <header className="top-bar">
      <button type="button" className="secondary-btn" onClick={onBackToDashboard}>
        ← Dashboard
      </button>

      <div className="brand">
        <strong>doc2fhir</strong>
        <span className="brand-sub">{filename ?? "PDF · Extraction · FHIR R4"}</span>
      </div>

      <div className="view-switch" role="group" aria-label="Workspace view">
        <button
          type="button"
          aria-pressed={view === "document"}
          className={view === "document" ? "is-active" : ""}
          onClick={() => onViewChange("document")}
        >
          Extracted
        </button>
        <button
          type="button"
          aria-pressed={view === "timeline"}
          className={view === "timeline" ? "is-active" : ""}
          disabled={!timelineAvailable}
          title={timelineAvailable ? undefined : "Available once extraction has completed"}
          onClick={() => onViewChange("timeline")}
        >
          Timeline
        </button>
      </div>

      <div className="search-group">
        <input
          type="search"
          aria-label="Search PDF and extracted details"
          placeholder="Search PDF & findings…"
          value={searchQuery}
          onChange={(e) => onSearchChange(e.target.value)}
        />
        {searchQuery.trim() && (
          <div className="search-nav">
            <span className="match-count" data-testid="search-match-count">
              {matchCount === 0 ? "0 matches" : `${activeMatchIndex + 1} / ${matchCount}`}
            </span>
            <button type="button" disabled={matchCount === 0} onClick={onPrevMatch} aria-label="Previous match">
              ↑
            </button>
            <button type="button" disabled={matchCount === 0} onClick={onNextMatch} aria-label="Next match">
              ↓
            </button>
            <button type="button" onClick={() => onSearchChange("")} aria-label="Clear search">
              ✕
            </button>
          </div>
        )}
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

import { useMemo, useRef, useState } from "react";
import {
  ArrowForwardIcon,
  CheckCircleIcon,
  ClinicalNotesIcon,
  DocumentIcon,
  PendingActionsIcon,
  RefreshIcon,
  SearchIcon,
  UploadFileIcon,
  WarningIcon,
} from "../shared/ui/Icons";
import type { RunResponse } from "../types/contracts";

interface DashboardProps {
  runs: RunResponse[];
  uploading: boolean;
  errorBanner: string | null;
  onUpload: (file: File) => void;
  onStartExtraction: (runId: string) => void;
  onOpenRun: (runId: string) => void;
  onRefresh: () => void;
  onDisconnect?: () => void;
}

type QueueFilter = "all" | "ready" | "completed";

function formatTime(iso?: string): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    year: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
}

export function Dashboard({
  runs,
  uploading,
  errorBanner,
  onUpload,
  onStartExtraction,
  onOpenRun,
  onRefresh,
  onDisconnect,
}: DashboardProps) {
  const inputRef = useRef<HTMLInputElement | null>(null);
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<QueueFilter>("all");

  const filteredRuns = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return runs;
    return runs.filter(
      (r) => r.filename.toLowerCase().includes(q) || r.run_id.toLowerCase().includes(q),
    );
  }, [runs, query]);

  const totalUploaded = runs.filter((r) => r.status === "uploaded").length;
  const totalRunning = runs.filter((r) => r.status === "processing").length;
  const totalCompleted = runs.filter((r) => r.status === "completed").length;

  const uploadedRuns = filteredRuns.filter((r) => r.status === "uploaded");
  const runningRuns = filteredRuns.filter((r) => r.status === "processing");
  const finishedRuns = filteredRuns.filter((r) => r.status === "completed" || r.status === "failed");

  const showReady = filter === "all" || filter === "ready";
  const showRunning = filter === "all" && runningRuns.length > 0;
  const showCompleted = filter === "all" || filter === "completed";

  return (
    <div className="dash-shell" data-testid="dashboard-view">
      <header className="dash-header">
        <div className="dash-header-inner">
          <div className="dash-brand">
            <div className="dash-brand-icon" aria-hidden="true">
              <ClinicalNotesIcon />
            </div>
            <div className="dash-brand-copy">
              <h1 className="m3-headline-md">doc2fhir</h1>
              <p className="m3-body-sm m3-muted">Clinical PDF Extraction &amp; FHIR R4 Dashboard</p>
            </div>
          </div>

          <div className="dash-actions">
            <div className="dash-search">
              <SearchIcon className="search-icon" />
              <input
                id="dashboard-search"
                name="dashboard-search"
                type="search"
                aria-label="Filter clinical charts"
                placeholder="Filter charts or IDs…"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
              />
            </div>

            <input
              id="dashboard-upload-pdf"
              name="dashboard-upload-pdf"
              ref={inputRef}
              type="file"
              accept=".pdf,application/pdf"
              aria-label="Upload clinical PDF"
              className="file-input"
              onChange={(e) => {
                const file = e.target.files?.[0];
                if (file) onUpload(file);
                e.target.value = "";
              }}
            />

            <button
              type="button"
              className="icon-circle-btn"
              onClick={onRefresh}
              aria-label="Refresh dashboard"
              title="Refresh chart list"
            >
              <RefreshIcon />
            </button>

            {onDisconnect && (
              <button type="button" className="pill-btn" onClick={onDisconnect}>
                Disconnect
              </button>
            )}

            <button
              type="button"
              className="m3-primary-pill"
              disabled={uploading}
              onClick={() => inputRef.current?.click()}
            >
              <UploadFileIcon />
              <span>{uploading ? "Uploading…" : "Upload PDF"}</span>
            </button>
          </div>
        </div>
      </header>

      {errorBanner && (
        <div className="dash-error-wrap">
          <div className="error-banner" role="alert">
            {errorBanner}
          </div>
        </div>
      )}

      <main className="dash-main">
        {/* Glanceable Pipeline Summary */}
        <section aria-label="Extraction pipeline summary" className="dash-kpi-grid">
          <div className="m3-card dash-kpi-card">
            <div className="dash-kpi-copy">
              <span className="m3-label-sm m3-muted">Ready to Extract</span>
              <span className="dash-kpi-val tabular-nums" data-testid="kpi-ready-count">
                {totalUploaded}
              </span>
            </div>
            <span className="dash-kpi-icon is-primary" aria-hidden="true">
              <PendingActionsIcon />
            </span>
          </div>

          <div className="m3-card dash-kpi-card">
            <div className="dash-kpi-copy">
              <span className="m3-label-sm m3-muted">Running Now</span>
              <span className="dash-kpi-val tabular-nums" data-testid="kpi-running-count">
                {totalRunning}
              </span>
            </div>
            <span className="dash-kpi-icon is-neutral" aria-hidden="true">
              <RefreshIcon />
            </span>
          </div>

          <div className="m3-card dash-kpi-card">
            <div className="dash-kpi-copy">
              <span className="m3-label-sm m3-muted">Completed &amp; FHIR Synced</span>
              <span className="dash-kpi-val is-success tabular-nums" data-testid="kpi-completed-count">
                {totalCompleted}
              </span>
            </div>
            <span className="dash-kpi-icon is-success" aria-hidden="true">
              <CheckCircleIcon />
            </span>
          </div>
        </section>

        {/* Filter Segmented Control */}
        <div className="dash-filter-bar">
          <div role="tablist" aria-label="Filter charts by status" className="seg-track">
            <button
              type="button"
              role="tab"
              aria-selected={filter === "all"}
              className={`seg-tab${filter === "all" ? " is-active" : ""}`}
              onClick={() => setFilter("all")}
            >
              All Charts ({runs.length})
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={filter === "ready"}
              className={`seg-tab${filter === "ready" ? " is-active" : ""}`}
              onClick={() => setFilter("ready")}
            >
              Ready ({totalUploaded})
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={filter === "completed"}
              className={`seg-tab${filter === "completed" ? " is-active" : ""}`}
              onClick={() => setFilter("completed")}
            >
              Completed ({totalCompleted})
            </button>
          </div>
        </div>

        {/* Running Now (shown whenever active) */}
        {showRunning && (
          <section className="dash-section" aria-label="Running Now">
            <div className="dash-section-head">
              <h2 className="m3-headline-md">Running Now</h2>
              <span className="m3-body-sm m3-muted tabular-nums">
                {runningRuns.length} active {runningRuns.length === 1 ? "job" : "jobs"}
              </span>
            </div>
            <div className="dash-list-card">
              {runningRuns.map((r) => (
                <div key={r.run_id} className="dash-row is-running" data-testid={`run-row-${r.run_id}`}>
                  <div className="dash-row-left">
                    <span className="dash-row-icon is-primary" aria-hidden="true">
                      <RefreshIcon />
                    </span>
                    <div className="dash-row-copy">
                      <div className="dash-row-title">
                        <button
                          type="button"
                          className="dash-row-link"
                          onClick={() => onOpenRun(r.run_id)}
                        >
                          {r.filename}
                        </button>
                        <code className="dash-id-pill tabular-nums" data-testid={`run-id-${r.run_id}`}>
                          #{r.run_id}
                        </code>
                      </div>
                      <span className="m3-body-sm m3-muted" data-testid={`run-message-${r.run_id}`}>
                        {r.message || "File will be available in a few minutes."} · Polling every 5s
                      </span>
                    </div>
                  </div>
                  <div className="dash-row-right">
                    <span className="m3-badge m3-badge-primary">Processing</span>
                    <button
                      type="button"
                      className="pill-btn"
                      data-testid={`view-running-btn-${r.run_id}`}
                      onClick={() => onOpenRun(r.run_id)}
                    >
                      View
                    </button>
                  </div>
                </div>
              ))}
            </div>
          </section>
        )}

        {/* Ready to Extract Section */}
        {showReady && uploadedRuns.length > 0 && (
          <section className="dash-section" aria-label="Uploaded Files Ready to Extract">
            <div className="dash-section-head">
              <h2 className="m3-headline-md">Ready to Extract</h2>
              <span className="m3-body-sm m3-muted tabular-nums">
                {uploadedRuns.length} {uploadedRuns.length === 1 ? "PDF" : "PDFs"} queued
              </span>
            </div>
            <div className="dash-list-card">
              {uploadedRuns.map((r) => (
                <div key={r.run_id} className="dash-row" data-testid={`run-row-${r.run_id}`}>
                  <div className="dash-row-left">
                    <span className="dash-row-icon is-primary" aria-hidden="true">
                      <DocumentIcon />
                    </span>
                    <div className="dash-row-copy">
                      <div className="dash-row-title">
                        <span className="m3-title-md">{r.filename}</span>
                        <code className="dash-id-pill tabular-nums">#{r.run_id}</code>
                      </div>
                      <span className="m3-body-sm m3-muted tabular-nums">
                        Uploaded {formatTime(r.created_at)} · Ready for extraction
                      </span>
                    </div>
                  </div>
                  <div className="dash-row-right">
                    <span className="m3-badge m3-badge-warning">Queued</span>
                    <button
                      type="button"
                      className="dash-outline-primary-btn"
                      data-testid={`start-btn-${r.run_id}`}
                      onClick={() => onStartExtraction(r.run_id)}
                    >
                      Start Extraction
                    </button>
                  </div>
                </div>
              ))}
            </div>
          </section>
        )}

        {/* Submitted Charts Section */}
        {showCompleted && (
          <section className="dash-section" aria-label="Submitted Charts">
            <div className="dash-section-head">
              <h2 className="m3-headline-md">Submitted Charts</h2>
              <span className="m3-body-sm m3-muted tabular-nums">
                {finishedRuns.length} processed {finishedRuns.length === 1 ? "chart" : "charts"}
              </span>
            </div>

            {finishedRuns.length === 0 ? (
              <div className="m3-card dash-empty-card">
                No completed charts match this filter. Upload a synthetic PDF above and click{" "}
                <strong>Start Extraction</strong>.
              </div>
            ) : (
              <div className="dash-list-card">
                {finishedRuns.map((r) => {
                  const isOk = r.status === "completed";
                  return (
                    <div key={r.run_id} className="dash-row" data-testid={`run-row-${r.run_id}`}>
                      <div className="dash-row-left">
                        <span
                          className={`dash-row-icon ${isOk ? "is-success" : "is-error"}`}
                          aria-hidden="true"
                        >
                          {isOk ? <CheckCircleIcon /> : <WarningIcon />}
                        </span>
                        <div className="dash-row-copy">
                          <div className="dash-row-title">
                            <span className="m3-title-md">{r.filename}</span>
                            <code className="dash-id-pill tabular-nums">#{r.run_id}</code>
                          </div>
                          <span className="m3-body-sm m3-muted tabular-nums">
                            {isOk
                              ? `${r.page_count ?? "?"} pages · ${r.findings_count ?? 0} findings · Finished ${formatTime(r.updated_at)}`
                              : `Failed ${formatTime(r.updated_at)} · ${r.error ?? r.message}`}
                          </span>
                        </div>
                      </div>
                      <div className="dash-row-right">
                        <span className={`m3-badge ${isOk ? "m3-badge-success" : "m3-badge-error"}`}>
                          {isOk ? "Completed" : "Failed"}
                        </span>
                        {isOk ? (
                          <button
                            type="button"
                            className="m3-primary-pill"
                            data-testid={`open-btn-${r.run_id}`}
                            onClick={() => onOpenRun(r.run_id)}
                          >
                            <span>Open Chart</span>
                            <ArrowForwardIcon />
                          </button>
                        ) : (
                          <button
                            type="button"
                            className="pill-btn"
                            data-testid={`retry-btn-${r.run_id}`}
                            onClick={() => onStartExtraction(r.run_id)}
                          >
                            Retry Extraction
                          </button>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </section>
        )}
      </main>
    </div>
  );
}

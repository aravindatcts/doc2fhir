import { useRef } from "react";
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

function formatTime(iso?: string): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString();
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

  const uploadedRuns = runs.filter((r) => r.status === "uploaded");
  const runningRuns = runs.filter((r) => r.status === "processing");
  const finishedRuns = runs.filter((r) => r.status === "completed" || r.status === "failed");

  return (
    <div className="dashboard-shell" data-testid="dashboard-view">
      <header className="top-bar">
        <div className="brand">
          <h1 className="brand-title" style={{ margin: 0, fontSize: "inherit", fontWeight: 700 }}>
            doc2fhir
          </h1>
          <span className="brand-sub">Clinical PDF Extraction &amp; FHIR R4 Dashboard</span>
        </div>

        <div className="dashboard-actions">
          <input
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
            className="primary-btn"
            disabled={uploading}
            onClick={() => inputRef.current?.click()}
          >
            {uploading ? "Uploading…" : "Upload PDF"}
          </button>
          <button type="button" className="secondary-btn" onClick={onRefresh}>
            Refresh
          </button>
          {onDisconnect && <button type="button" className="secondary-btn" onClick={onDisconnect}>Disconnect</button>}
        </div>
      </header>

      {errorBanner && (
        <div className="error-banner" role="alert">
          {errorBanner}
        </div>
      )}

      <main className="dashboard-main">
        {uploadedRuns.length > 0 && (
          <section className="dash-section" aria-label="Uploaded Files Ready to Extract">
            <h2>Ready to Extract ({uploadedRuns.length})</h2>
            <div className="run-table">
              {uploadedRuns.map((r) => (
                <div key={r.run_id} className="run-row" data-testid={`run-row-${r.run_id}`}>
                  <div className="run-info">
                    <div className="run-title-line">
                      <strong>{r.filename}</strong>
                      <code className="run-id-tag">#{r.run_id}</code>
                    </div>
                    <span className="run-meta">
                      Uploaded {formatTime(r.created_at)} · {r.message}
                    </span>
                  </div>
                  <div className="run-controls">
                    <span className="badge badge-uploaded">uploaded</span>
                    <button
                      type="button"
                      className="primary-btn"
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

        <section className="dash-section" aria-label="Running Now">
          <h2>Running Now ({runningRuns.length})</h2>
          {runningRuns.length === 0 ? (
            <div className="dash-empty">No extractions currently running.</div>
          ) : (
            <div className="run-table">
              {runningRuns.map((r) => (
                <div
                  key={r.run_id}
                  className="run-row is-running"
                  data-testid={`run-row-${r.run_id}`}
                >
                  <div className="run-info">
                    <div className="run-title-line">
                      <button
                        type="button"
                        className="run-link-btn"
                        onClick={() => onOpenRun(r.run_id)}
                      >
                        {r.filename}
                      </button>
                      <code className="run-id-tag" data-testid={`run-id-${r.run_id}`}>
                        #{r.run_id}
                      </code>
                    </div>
                    <span className="run-meta" data-testid={`run-message-${r.run_id}`}>
                      {r.message || "File will be available in a few minutes."}
                    </span>
                    <span className="run-meta">
                      Started {formatTime(r.updated_at)} · Polling every 5 seconds
                    </span>
                  </div>
                  <div className="run-controls">
                    <span className="badge badge-processing">processing</span>
                    <button
                      type="button"
                      className="secondary-btn"
                      data-testid={`view-running-btn-${r.run_id}`}
                      onClick={() => onOpenRun(r.run_id)}
                    >
                      View
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </section>

        <section className="dash-section" aria-label="Submitted Files">
          <h2>Submitted Files ({finishedRuns.length})</h2>
          {finishedRuns.length === 0 ? (
            <div className="dash-empty">
              No completed files yet. Upload a synthetic PDF above and click <strong>Start Extraction</strong>.
            </div>
          ) : (
            <div className="run-table">
              {finishedRuns.map((r) => (
                <div key={r.run_id} className="run-row" data-testid={`run-row-${r.run_id}`}>
                  <div className="run-info">
                    <div className="run-title-line">
                      <strong>{r.filename}</strong>
                      <code className="run-id-tag">#{r.run_id}</code>
                    </div>
                    <span className="run-meta">
                      {r.status === "completed"
                        ? `${r.page_count ?? "?"} pages · ${r.findings_count ?? 0} findings · Finished ${formatTime(r.updated_at)}`
                        : `Failed ${formatTime(r.updated_at)} · ${r.error ?? r.message}`}
                    </span>
                  </div>
                  <div className="run-controls">
                    <span className={`badge badge-${r.status}`}>{r.status}</span>
                    {r.status === "completed" ? (
                      <button
                        type="button"
                        className="primary-btn"
                        data-testid={`open-btn-${r.run_id}`}
                        onClick={() => onOpenRun(r.run_id)}
                      >
                        Open
                      </button>
                    ) : (
                      <button
                        type="button"
                        className="secondary-btn"
                        data-testid={`retry-btn-${r.run_id}`}
                        onClick={() => onStartExtraction(r.run_id)}
                      >
                        Retry Extraction
                      </button>
                    )}
                  </div>
                </div>
              ))}
            </div>
          )}
        </section>
      </main>
    </div>
  );
}

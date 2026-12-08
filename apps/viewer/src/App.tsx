import { useCallback, useMemo, useState } from "react";
import {
  initialRunIdFromUrl,
  initialViewFromUrl,
  setRunIdInUrl,
  setViewInUrl,
} from "./app/useUrlState";
import { Dashboard } from "./components/Dashboard";
import type { TimelineScope } from "./components/TimelinePane";
import type { WorkspaceView } from "./components/TopBar";
import { useDocumentWorkspace } from "./features/document-viewer/hooks/useDocumentWorkspace";
import { useRuns } from "./features/runs/hooks/useRuns";
import { useSofa } from "./features/sofa/hooks/useSofa";
import { useTimeline } from "./features/timeline/hooks/useTimeline";
import { WorkspacePage } from "./pages/WorkspacePage";
import type { TimelineEvent } from "./types/contracts";

export function App() {
  const [auth, setAuth] = useState<{ token: string | null; session: number }>({ token: null, session: 0 });
  return <ConnectedApp key={auth.session} token={auth.token} onToken={(token) => {
    setAuth((previous) => ({ token, session: previous.session + 1 }));
  }} />;
}

function TokenForm({ retry, onToken }: { retry: boolean; onToken: (token: string) => void }) {
  const [token, setToken] = useState("");
  return <main className="dashboard-main">
    <form className="review-panel" onSubmit={(event) => {
      event.preventDefault();
      if (token.trim()) onToken(token.trim());
    }}>
      <h1>Connect to doc2fhir</h1>
      {retry && <p role="alert">The API did not accept this token.</p>}
      <div className="review-actions">
        <label htmlFor="viewer-token">API token</label>
        <input id="viewer-token" type="password" value={token} onChange={(event) => setToken(event.target.value)} autoComplete="off" required />
        <button type="submit" className="primary-btn">Connect</button>
      </div>
    </form>
  </main>;
}

function ConnectedApp({ token, onToken }: { token: string | null; onToken: (token: string | null) => void }) {
  const initialRunId = useMemo(initialRunIdFromUrl, []);
  const [view, setView] = useState<WorkspaceView>(initialViewFromUrl);

  const runsState = useRuns(initialRunId, token);
  const docState = useDocumentWorkspace(runsState.openRun);
  const timelineState = useTimeline(runsState.openRun, view, token);
  const sofaState = useSofa(
    runsState.openRun,
    view,
    timelineState.scope,
    timelineState.patientId,
    token,
  );

  const handleOpenRun = useCallback(
    async (runId: string) => {
      docState.resetForRun();
      timelineState.resetForRun();
      sofaState.resetForRun();
      const full = await runsState.openRunById(runId);
      if (full) {
        setRunIdInUrl(runId);
      }
    },
    [docState.resetForRun, timelineState.resetForRun, sofaState.resetForRun, runsState.openRunById],
  );

  const handleBackToDashboard = useCallback(() => {
    setRunIdInUrl(null);
    runsState.closeRun();
  }, [runsState.closeRun]);

  const handleViewChange = useCallback((next: WorkspaceView) => {
    setView(next);
    setViewInUrl(next);
  }, []);

  const handleSelectEvent = useCallback(
    (event: TimelineEvent) => {
      timelineState.setSelectedEventId(event.id);
      docState.highlightTimelineEvent(event);
    },
    [timelineState.setSelectedEventId, docState.highlightTimelineEvent],
  );

  const handleScopeChange = useCallback(
    (next: TimelineScope) => {
      docState.clearEventHighlights();
      timelineState.changeScope(next);
    },
    [docState.clearEventHighlights, timelineState.changeScope],
  );

  const handleRefreshTimeline = useCallback(() => {
    timelineState.refresh();
    sofaState.refresh();
  }, [timelineState.refresh, sofaState.refresh]);

  if (runsState.needsToken) return <TokenForm retry={token !== null} onToken={onToken} />;

  if (!runsState.openRun) {
    return (
      <Dashboard
        runs={runsState.runs}
        uploading={runsState.uploading}
        errorBanner={runsState.errorBanner}
        onUpload={(file) => void runsState.handleUpload(file)}
        onStartExtraction={(id) => void runsState.handleStartExtraction(id)}
        onOpenRun={(id) => void handleOpenRun(id)}
        onRefresh={() => void runsState.refreshRuns()}
        onDisconnect={token ? () => onToken(null) : undefined}
      />
    );
  }

  return (
    <WorkspacePage
      token={token}
      openRun={runsState.openRun}
      errorBanner={runsState.errorBanner}
      view={view}
      activePage={docState.activePage}
      pdfPageCount={docState.pdfPageCount}
      patient={docState.patient}
      findings={docState.findings}
      issues={docState.issues}
      bundle={docState.bundle}
      documentId={docState.documentId}
      patientSelected={docState.patientSelected}
      selectedFindingIds={docState.selectedFindingIds}
      searchQuery={docState.searchQuery}
      matchCount={docState.searchResult.matches.length}
      activeMatchIndex={docState.activeMatchIndex}
      searchMatchedFindingIds={docState.searchResult.matchedFindingIds}
      highlights={docState.highlights}
      fhirResources={docState.fhirResources}
      fhirContextLabel={docState.fhirContextLabel}
      timeline={timelineState.timeline}
      timelineLoading={timelineState.loading}
      timelineError={timelineState.error}
      selectedEventId={timelineState.selectedEventId}
      timelineScope={timelineState.scope}
      timelinePatientId={timelineState.patientId}
      summary={timelineState.summary}
      sofa={sofaState}
      onViewChange={handleViewChange}
      onBackToDashboard={handleBackToDashboard}
      onSearchChange={docState.handleSearchChange}
      onPrevMatch={() => docState.jumpToMatch(docState.activeMatchIndex - 1)}
      onNextMatch={() => docState.jumpToMatch(docState.activeMatchIndex + 1)}
      onPageChange={docState.setActivePage}
      onPageCountLoaded={docState.setPdfPageCount}
      onPdfTextIndexed={docState.setPdfTextPages}
      onSelectFindings={docState.selectFindings}
      onSelectPatient={docState.selectPatient}
      onSelectEvent={handleSelectEvent}
      onSelectEventId={timelineState.setSelectedEventId}
      onRefreshTimeline={handleRefreshTimeline}
      onScopeChange={handleScopeChange}
      onGenerateSummary={() => void timelineState.generateSummary()}
    />
  );
}

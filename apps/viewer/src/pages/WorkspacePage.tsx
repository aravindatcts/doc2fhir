import { ExtractedPane } from "../components/ExtractedPane";
import { FhirPane } from "../components/FhirPane";
import { PdfPane } from "../components/PdfPane";
import { TimelinePane, type SummaryState, type TimelineScope } from "../components/TimelinePane";
import { TopBar, type WorkspaceView } from "../components/TopBar";
import { ReviewPanel } from "../features/review/ReviewPanel";
import type { PdfHighlight } from "../lib/highlighting";
import type { PageTextIndex } from "../lib/search";
import type {
  FhirBundle,
  FhirResource,
  Finding,
  Issue,
  PatientContext,
  RunResponse,
  TimelineEvent,
  TimelineResponse,
} from "../types/contracts";

interface WorkspacePageProps {
  token?: string | null;
  openRun: RunResponse;
  errorBanner: string | null;
  view: WorkspaceView;
  activePage: number;
  pdfPageCount: number;
  patient: PatientContext | null;
  findings: Finding[];
  issues: Issue[];
  bundle?: FhirBundle;
  documentId: string | null;
  patientSelected: boolean;
  selectedFindingIds: Set<string>;
  searchQuery: string;
  matchCount: number;
  activeMatchIndex: number;
  searchMatchedFindingIds: Set<string>;
  highlights: PdfHighlight[];
  fhirResources: FhirResource[];
  fhirContextLabel: string;
  timeline: TimelineResponse | null;
  timelineLoading: boolean;
  timelineError: string | null;
  selectedEventId: string | null;
  timelineScope: TimelineScope;
  timelinePatientId: string | null;
  summary: SummaryState;
  onViewChange: (next: WorkspaceView) => void;
  onBackToDashboard: () => void;
  onSearchChange: (q: string) => void;
  onPrevMatch: () => void;
  onNextMatch: () => void;
  onPageChange: (page: number) => void;
  onPageCountLoaded: (count: number) => void;
  onPdfTextIndexed: (pages: PageTextIndex[]) => void;
  onSelectFindings: (picked: Finding[]) => void;
  onSelectPatient: () => void;
  onSelectEvent: (event: TimelineEvent) => void;
  onSelectEventId: (eventId: string) => void;
  onRefreshTimeline: () => void;
  onScopeChange: (scope: TimelineScope) => void;
  onGenerateSummary: () => void;
}

export function WorkspacePage({
  token,
  openRun,
  errorBanner,
  view,
  activePage,
  pdfPageCount,
  patient,
  findings,
  issues,
  bundle,
  documentId,
  patientSelected,
  selectedFindingIds,
  searchQuery,
  matchCount,
  activeMatchIndex,
  searchMatchedFindingIds,
  highlights,
  fhirResources,
  fhirContextLabel,
  timeline,
  timelineLoading,
  timelineError,
  selectedEventId,
  timelineScope,
  timelinePatientId,
  summary,
  onViewChange,
  onBackToDashboard,
  onSearchChange,
  onPrevMatch,
  onNextMatch,
  onPageChange,
  onPageCountLoaded,
  onPdfTextIndexed,
  onSelectFindings,
  onSelectPatient,
  onSelectEvent,
  onSelectEventId,
  onRefreshTimeline,
  onScopeChange,
  onGenerateSummary,
}: WorkspacePageProps) {
  const statusMessage =
    openRun.status === "processing"
      ? openRun.message || "File will be available in a few minutes."
      : openRun.status === "failed"
        ? `Failed: ${openRun.error ?? openRun.message}`
        : null;

  return (
    <div className="app-shell">
      <TopBar
        filename={openRun.filename}
        runStatus={openRun.status}
        statusMessage={statusMessage}
        searchQuery={searchQuery}
        matchCount={matchCount}
        activeMatchIndex={activeMatchIndex}
        view={view}
        timelineAvailable={openRun.status === "completed"}
        onViewChange={onViewChange}
        onBackToDashboard={onBackToDashboard}
        onSearchChange={onSearchChange}
        onPrevMatch={onPrevMatch}
        onNextMatch={onNextMatch}
      />

      {errorBanner && (
        <div className="error-banner" role="alert">
          {errorBanner}
        </div>
      )}

      {openRun.status === "processing" && (
        <div className="processing-banner" data-testid="processing-banner">
          <strong>{openRun.message || "Running extraction and FHIR conversion…"}</strong> Checking automatically every 5 seconds.
        </div>
      )}

      <main className="split-workspace">
        <PdfPane
          token={token}
          pdfUrl={openRun.pdf_url}
          pageNumber={activePage}
          pageCount={openRun.findings?.source.page_count ?? pdfPageCount}
          highlights={highlights}
          onPageChange={onPageChange}
          onPageCountLoaded={onPageCountLoaded}
          onPdfTextIndexed={onPdfTextIndexed}
          onHighlightClick={(fid) => {
            const hit = findings.find((f) => f.finding_id === fid);
            if (hit) onSelectFindings([hit]);
            if (view === "timeline" && timeline) {
              const ev = [...timeline.days.flatMap((d) => d.events), ...(timeline.review ?? [])].find(
                (e) => e.finding_id === fid,
              );
              if (ev) onSelectEventId(ev.id);
            }
          }}
        />
        {view === "timeline" && openRun.status === "completed" ? (
          <TimelinePane
            timeline={timeline}
            loading={timelineLoading}
            error={timelineError}
            documentId={documentId}
            selectedEventId={selectedEventId}
            onSelectEvent={onSelectEvent}
            onRefresh={onRefreshTimeline}
            scope={timelineScope}
            onScopeChange={timelinePatientId ? onScopeChange : undefined}
            summary={summary}
            onGenerateSummary={onGenerateSummary}
          />
        ) : (
          <ExtractedPane
            patient={patient}
            isPatientSelected={patientSelected}
            onSelectPatient={onSelectPatient}
            findings={findings}
            issues={issues}
            activePage={activePage}
            selectedFindingIds={selectedFindingIds}
            searchMatchedFindingIds={searchMatchedFindingIds}
            onSelectFindings={onSelectFindings}
            review={openRun.status === "completed" && openRun.findings && (
              <ReviewPanel key={openRun.run_id} token={token} runId={openRun.run_id} findings={findings} onSelect={(finding) => onSelectFindings([finding])} />
            )}
          />
        )}
      </main>

      <FhirPane
        resources={fhirResources}
        contextLabel={fhirContextLabel}
        bundle={bundle}
        findings={findings}
        activePage={activePage}
        pageCount={openRun.findings?.source.page_count ?? pdfPageCount}
        selectedFindingIds={selectedFindingIds}
        patientSelected={patientSelected}
        onSelectFindingId={(fid) => {
          const hit = findings.find((f) => f.finding_id === fid);
          if (hit) onSelectFindings([hit]);
        }}
        onSelectPatient={onSelectPatient}
      />
    </div>
  );
}

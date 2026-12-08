import { ClinicalDecisionPane } from "../components/ClinicalDecisionPane";
import { ExtractedPane } from "../components/ExtractedPane";
import { FhirPane } from "../components/FhirPane";
import { PdfPane } from "../components/PdfPane";
import { TimelinePane, type SummaryState, type TimelineScope } from "../components/TimelinePane";
import { TopBar, type WorkspaceView } from "../components/TopBar";
import { ReviewPanel } from "../features/review/ReviewPanel";
import type { SofaState } from "../features/sofa/hooks/useSofa";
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
  sofa: SofaState;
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
  sofa,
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

  const isCompleted = openRun.status === "completed";
  const effectiveView: WorkspaceView =
    !isCompleted && (view === "decision" || view === "timeline") ? "extracted" : view;

  const fhirCount =
    timeline?.sources.fhir_server.status === "ok" && timeline.sources.fhir_server.resources > 0
      ? timeline.sources.fhir_server.resources
      : (bundle?.entry?.length ?? 0);
  const heldCount = findings.filter((f) => f.status === "needs_review").length;

  const firstSelectedFinding =
    selectedFindingIds.size > 0
      ? findings.find((f) => selectedFindingIds.has(f.finding_id))
      : undefined;
  const pageFindingCount = findings.filter((f) => f.citations.some((c) => c.page === activePage)).length;
  const pdfBadgeText = firstSelectedFinding
    ? `${firstSelectedFinding.label}${
        firstSelectedFinding.value_text ? ` · ${firstSelectedFinding.value_text}` : ""
      }${firstSelectedFinding.unit ? ` ${firstSelectedFinding.unit}` : ""}`
    : pageFindingCount > 0
      ? `${pageFindingCount} extracted ${pageFindingCount === 1 ? "value" : "values"}`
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
        view={effectiveView}
        timelineAvailable={isCompleted}
        fhirCount={fhirCount}
        heldCount={heldCount}
        refreshing={timelineLoading || sofa.loading}
        onViewChange={onViewChange}
        onBackToDashboard={onBackToDashboard}
        onSearchChange={onSearchChange}
        onPrevMatch={onPrevMatch}
        onNextMatch={onNextMatch}
        onRefresh={isCompleted ? onRefreshTimeline : undefined}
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
          badgeText={pdfBadgeText}
          onPageChange={onPageChange}
          onPageCountLoaded={onPageCountLoaded}
          onPdfTextIndexed={onPdfTextIndexed}
          onHighlightClick={(fid) => {
            const hit = findings.find((f) => f.finding_id === fid);
            if (hit) onSelectFindings([hit]);
            if ((effectiveView === "timeline" || effectiveView === "decision") && timeline) {
              const ev = [...timeline.days.flatMap((d) => d.events), ...(timeline.review ?? [])].find(
                (e) => e.finding_id === fid,
              );
              if (ev) onSelectEventId(ev.id);
            }
          }}
        />

        <div className="workspace-right-col" role="tabpanel" aria-labelledby={`tab-${effectiveView}`}>
          {effectiveView === "fhir" ? (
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
          ) : effectiveView === "decision" ? (
            <ClinicalDecisionPane
              patient={patient}
              timeline={timeline}
              sofa={sofa}
              heldCount={heldCount}
              selectedEventId={selectedEventId}
              onSelectEvent={onSelectEvent}
              onViewAllTrends={() => onViewChange("timeline")}
              onOpenReviewQueue={() => onViewChange("extracted")}
            />
          ) : effectiveView === "timeline" ? (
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
              sofa={sofa}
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
              review={
                openRun.status === "completed" &&
                openRun.findings && (
                  <ReviewPanel
                    key={openRun.run_id}
                    token={token}
                    runId={openRun.run_id}
                    findings={findings}
                    onSelect={(finding) => onSelectFindings([finding])}
                  />
                )
              }
            />
          )}
        </div>
      </main>
    </div>
  );
}

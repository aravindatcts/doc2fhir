import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { fetchRun, fetchTimeline, listRuns, POLL_INTERVAL_MS, startRun, uploadPdf } from "./api/client";
import { Dashboard } from "./components/Dashboard";
import { ExtractedPane } from "./components/ExtractedPane";
import { FhirPane } from "./components/FhirPane";
import { PdfPane } from "./components/PdfPane";
import { TimelinePane } from "./components/TimelinePane";
import { TopBar, type WorkspaceView } from "./components/TopBar";
import {
  bundleResources,
  fhirResourcesForFinding,
  fhirResourcesForPage,
  highlightsForFindings,
  primaryPageOfFinding,
  type PdfHighlight,
} from "./lib/highlighting";
import { searchPdfAndFindings, type PageTextIndex } from "./lib/search";
import type { Finding, RunResponse, TimelineEvent, TimelineResponse } from "./types/contracts";

function initialRunIdFromUrl(): string | null {
  const params = new URLSearchParams(window.location.search);
  return params.get("run");
}

function setRunIdInUrl(runId: string | null) {
  const url = new URL(window.location.href);
  if (runId) {
    url.searchParams.set("run", runId);
  } else {
    url.searchParams.delete("run");
    url.searchParams.delete("view");
  }
  window.history.replaceState({}, "", url.toString());
}

function initialViewFromUrl(): WorkspaceView {
  return new URLSearchParams(window.location.search).get("view") === "timeline" ? "timeline" : "document";
}

function setViewInUrl(view: WorkspaceView) {
  const url = new URL(window.location.href);
  if (view === "timeline") {
    url.searchParams.set("view", "timeline");
  } else {
    url.searchParams.delete("view");
  }
  window.history.replaceState({}, "", url.toString());
}

export function App() {
  const [runs, setRuns] = useState<RunResponse[]>([]);
  const [uploading, setUploading] = useState(false);
  const [openRun, setOpenRun] = useState<RunResponse | null>(null);
  const [errorBanner, setErrorBanner] = useState<string | null>(null);
  const [activePage, setActivePage] = useState<number>(1);
  const [pdfPageCount, setPdfPageCount] = useState<number>(1);
  const [pdfTextPages, setPdfTextPages] = useState<PageTextIndex[]>([]);
  const [selectedFindings, setSelectedFindings] = useState<Finding[]>([]);
  const [patientSelected, setPatientSelected] = useState<boolean>(false);
  const [searchQuery, setSearchQuery] = useState<string>("");
  const [activeMatchIndex, setActiveMatchIndex] = useState<number>(0);
  const [view, setView] = useState<WorkspaceView>(initialViewFromUrl);
  const [timeline, setTimeline] = useState<TimelineResponse | null>(null);
  const [timelineLoading, setTimelineLoading] = useState(false);
  const [timelineError, setTimelineError] = useState<string | null>(null);
  const [selectedEventId, setSelectedEventId] = useState<string | null>(null);
  const [eventHighlights, setEventHighlights] = useState<PdfHighlight[]>([]);
  const timelineRunRef = useRef<string | null>(null);

  const refreshRuns = useCallback(async () => {
    try {
      const items = await listRuns();
      setRuns(items);
    } catch (err: unknown) {
      setErrorBanner(err instanceof Error ? err.message : "Failed to load runs");
    }
  }, []);

  const handleOpenRun = useCallback(async (runId: string) => {
    setErrorBanner(null);
    setSelectedFindings([]);
    setPatientSelected(false);
    setSearchQuery("");
    setActiveMatchIndex(0);
    setActivePage(1);
    setPdfTextPages([]);
    setTimeline(null);
    setTimelineError(null);
    setSelectedEventId(null);
    setEventHighlights([]);
    timelineRunRef.current = null;
    try {
      const full = await fetchRun(runId);
      setOpenRun(full);
      setRunIdInUrl(runId);
    } catch (err: unknown) {
      setErrorBanner(err instanceof Error ? err.message : "Failed to open file");
    }
  }, []);

  // Load runs on mount; if URL specifies ?run=<id>, open it directly.
  useEffect(() => {
    void refreshRuns();
    const urlRunId = initialRunIdFromUrl();
    if (urlRunId) {
      void handleOpenRun(urlRunId);
    }
  }, [refreshRuns, handleOpenRun]);

  // Poll GET /api/runs every 5 seconds while any run on the dashboard is processing.
  const hasRunningJobs = runs.some((r) => r.status === "processing");
  useEffect(() => {
    if (!hasRunningJobs) return;
    const timer = window.setInterval(() => {
      void refreshRuns();
    }, POLL_INTERVAL_MS);
    return () => window.clearInterval(timer);
  }, [hasRunningJobs, refreshRuns]);

  // Also poll openRun every 5 seconds if the user opened a still-processing run directly via URL.
  useEffect(() => {
    if (!openRun || openRun.status !== "processing") return;
    const runId = openRun.run_id;
    let cancelled = false;
    const timer = window.setInterval(() => {
      fetchRun(runId)
        .then((next) => {
          if (!cancelled) setOpenRun(next);
        })
        .catch(() => {});
    }, POLL_INTERVAL_MS);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [openRun?.run_id, openRun?.status]);

  const loadTimeline = useCallback(async (runId: string) => {
    timelineRunRef.current = runId;
    setTimelineLoading(true);
    setTimelineError(null);
    try {
      const data = await fetchTimeline(runId);
      if (timelineRunRef.current === runId) setTimeline(data);
    } catch (err: unknown) {
      if (timelineRunRef.current === runId) {
        setTimelineError(err instanceof Error ? err.message : "Failed to load the timeline");
      }
    } finally {
      if (timelineRunRef.current === runId) setTimelineLoading(false);
    }
  }, []);

  // Load the timeline the first time the Timeline view is shown for a completed run.
  useEffect(() => {
    if (view !== "timeline" || !openRun || openRun.status !== "completed") return;
    if (timelineRunRef.current === openRun.run_id) return;
    void loadTimeline(openRun.run_id);
  }, [view, openRun?.run_id, openRun?.status, loadTimeline]);

  const handleViewChange = (next: WorkspaceView) => {
    setView(next);
    setViewInUrl(next);
  };

  const handleUpload = async (file: File) => {
    setErrorBanner(null);
    setUploading(true);
    try {
      const created = await uploadPdf(file);
      setRuns((prev) => [created, ...prev.filter((r) => r.run_id !== created.run_id)]);
    } catch (err: unknown) {
      setErrorBanner(err instanceof Error ? err.message : "Upload failed");
    } finally {
      setUploading(false);
    }
  };

  const handleStartExtraction = async (runId: string) => {
    setErrorBanner(null);
    try {
      const started = await startRun(runId);
      setRuns((prev) => prev.map((r) => (r.run_id === runId ? started : r)));
    } catch (err: unknown) {
      setErrorBanner(err instanceof Error ? err.message : "Failed to start extraction");
    }
  };

  const handleBackToDashboard = () => {
    setOpenRun(null);
    setRunIdInUrl(null);
    void refreshRuns();
  };

  const patient = openRun?.findings?.patient ?? null;
  const findings = openRun?.findings?.findings ?? [];
  const issues = openRun?.findings?.issues ?? [];

  const searchResult = useMemo(
    () => searchPdfAndFindings(searchQuery, pdfTextPages, findings),
    [searchQuery, pdfTextPages, findings],
  );

  const selectedFindingIds = useMemo(
    () => new Set(selectedFindings.map((f) => f.finding_id)),
    [selectedFindings],
  );

  const patientHighlights = useMemo<PdfHighlight[]>(() => {
    if (!patientSelected || !patient) return [];
    return patient.citations.flatMap((c) =>
      c.bboxes.map((box) => ({
        page: c.page,
        x0: box.x0,
        y0: box.y0,
        x1: box.x1,
        y1: box.y1,
        kind: "selected" as const,
      })),
    );
  }, [patientSelected, patient]);

  const highlights = useMemo(
    () => [
      ...searchResult.pdfHighlights,
      ...patientHighlights,
      ...highlightsForFindings(selectedFindings, "selected"),
      ...eventHighlights,
    ],
    [searchResult.pdfHighlights, patientHighlights, selectedFindings, eventHighlights],
  );

  const fhirResources = useMemo(() => {
    if (!openRun?.bundle) return [];
    if (patientSelected) {
      return bundleResources(openRun.bundle).filter((r) => r.resourceType === "Patient");
    }
    if (selectedFindings.length > 0) {
      return selectedFindings.flatMap((f) => fhirResourcesForFinding(f.finding_id, openRun.bundle));
    }
    if (searchResult.matchedFindingIds.size > 0) {
      return Array.from(searchResult.matchedFindingIds).flatMap((fid) =>
        fhirResourcesForFinding(fid, openRun.bundle),
      );
    }
    return fhirResourcesForPage(activePage, findings, openRun.bundle);
  }, [openRun?.bundle, patientSelected, selectedFindings, searchResult.matchedFindingIds, activePage, findings]);

  const fhirContextLabel = patientSelected
    ? `Patient (${patient?.name ?? patient?.mrn ?? "Identity"})`
    : selectedFindings.length > 0
      ? selectedFindings.map((f) => f.label).join(", ")
      : searchResult.matchedFindingIds.size > 0
        ? `Search "${searchQuery.trim()}"`
        : `Page ${activePage}`;

  const handleSelectFindings = (picked: Finding[]) => {
    setPatientSelected(false);
    setEventHighlights([]);
    setSelectedFindings(picked);
    if (picked.length > 0) {
      setActivePage(primaryPageOfFinding(picked[0]));
    }
  };

  const handleSelectPatient = () => {
    setSelectedFindings([]);
    setEventHighlights([]);
    setPatientSelected(true);
    const firstPage = patient?.citations[0]?.page;
    if (firstPage) {
      setActivePage(firstPage);
    }
  };

  const documentId = openRun?.findings?.source.document_id ?? null;

  /** A timeline event: show its finding (PDF highlight + FHIR resources) or, failing that, its cited boxes. */
  const handleSelectEvent = (event: TimelineEvent) => {
    setSelectedEventId(event.id);
    const finding =
      event.finding_id && event.sources.includes("run")
        ? findings.find((f) => f.finding_id === event.finding_id)
        : undefined;
    if (finding) {
      handleSelectFindings([finding]);
      return;
    }
    setPatientSelected(false);
    setSelectedFindings([]);
    const cites = event.citations.filter(
      (c) => c.page !== null && (!documentId || c.document_id === documentId),
    );
    setEventHighlights(
      cites.flatMap((c) =>
        c.bboxes.map((b) => ({
          page: c.page as number,
          x0: b[0],
          y0: b[1],
          x1: b[2],
          y1: b[3],
          kind: "selected" as const,
        })),
      ),
    );
    if (cites[0]?.page) setActivePage(cites[0].page);
  };

  const handleSearchChange = (q: string) => {
    setSearchQuery(q);
    setActiveMatchIndex(0);
    const next = searchPdfAndFindings(q, pdfTextPages, findings);
    if (next.matches.length > 0) {
      setActivePage(next.matches[0].page);
    }
  };

  const jumpToMatch = (idx: number) => {
    if (searchResult.matches.length === 0) return;
    const wrapped = (idx + searchResult.matches.length) % searchResult.matches.length;
    setActiveMatchIndex(wrapped);
    const match = searchResult.matches[wrapped];
    setActivePage(match.page);
    if (match.findingId) {
      const found = findings.find((f) => f.finding_id === match.findingId);
      if (found) setSelectedFindings([found]);
    }
  };

  if (!openRun) {
    return (
      <Dashboard
        runs={runs}
        uploading={uploading}
        errorBanner={errorBanner}
        onUpload={handleUpload}
        onStartExtraction={handleStartExtraction}
        onOpenRun={handleOpenRun}
        onRefresh={() => void refreshRuns()}
      />
    );
  }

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
        matchCount={searchResult.matches.length}
        activeMatchIndex={activeMatchIndex}
        view={view}
        timelineAvailable={openRun.status === "completed"}
        onViewChange={handleViewChange}
        onBackToDashboard={handleBackToDashboard}
        onSearchChange={handleSearchChange}
        onPrevMatch={() => jumpToMatch(activeMatchIndex - 1)}
        onNextMatch={() => jumpToMatch(activeMatchIndex + 1)}
      />

      {errorBanner && (
        <div className="error-banner" role="alert">
          {errorBanner}
        </div>
      )}

      {openRun.status === "processing" && (
        <div className="processing-banner" data-testid="processing-banner">
          <strong>Running LLM extraction &amp; FHIR conversion…</strong> File will be available in a few
          minutes. Checking automatically every 5 seconds.
        </div>
      )}

      <main className="split-workspace">
        <PdfPane
          pdfUrl={openRun.pdf_url}
          pageNumber={activePage}
          pageCount={openRun.findings?.source.page_count ?? pdfPageCount}
          highlights={highlights}
          onPageChange={setActivePage}
          onPageCountLoaded={setPdfPageCount}
          onPdfTextIndexed={setPdfTextPages}
          onHighlightClick={(fid) => {
            const hit = findings.find((f) => f.finding_id === fid);
            if (hit) setSelectedFindings([hit]);
            if (view === "timeline" && timeline) {
              const ev = timeline.days.flatMap((d) => d.events).find((e) => e.finding_id === fid);
              if (ev) setSelectedEventId(ev.id);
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
            onSelectEvent={handleSelectEvent}
            onRefresh={() => void loadTimeline(openRun.run_id)}
          />
        ) : (
          <ExtractedPane
            patient={patient}
            isPatientSelected={patientSelected}
            onSelectPatient={handleSelectPatient}
            findings={findings}
            issues={issues}
            activePage={activePage}
            selectedFindingIds={selectedFindingIds}
            searchMatchedFindingIds={searchResult.matchedFindingIds}
            onSelectFindings={handleSelectFindings}
          />
        )}
      </main>

      <FhirPane
        resources={fhirResources}
        contextLabel={fhirContextLabel}
        bundle={openRun.bundle}
        findings={findings}
        activePage={activePage}
        pageCount={openRun.findings?.source.page_count ?? pdfPageCount}
        selectedFindingIds={selectedFindingIds}
        patientSelected={patientSelected}
        onSelectFindingId={(fid) => {
          const hit = findings.find((f) => f.finding_id === fid);
          if (hit) handleSelectFindings([hit]);
        }}
        onSelectPatient={handleSelectPatient}
      />
    </div>
  );
}

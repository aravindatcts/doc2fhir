import { useCallback, useEffect, useMemo, useState } from "react";
import {
  bundleResources,
  fhirResourcesForFinding,
  fhirResourcesForPage,
  highlightsForFindings,
  primaryPageOfFinding,
  type PdfHighlight,
} from "../../../lib/highlighting";
import { searchPdfAndFindings, type PageTextIndex } from "../../../lib/search";
import type { Finding, RunResponse, TimelineEvent } from "../../../types/contracts";

export function useDocumentWorkspace(openRun: RunResponse | null) {
  const [activePage, setActivePage] = useState<number>(1);
  const [pdfPageCount, setPdfPageCount] = useState<number>(1);
  const [pdfTextPages, setPdfTextPages] = useState<PageTextIndex[]>([]);
  const [selectedFindings, setSelectedFindings] = useState<Finding[]>([]);
  const [patientSelected, setPatientSelected] = useState<boolean>(false);
  const [searchQuery, setSearchQuery] = useState<string>("");
  const [activeMatchIndex, setActiveMatchIndex] = useState<number>(0);
  const [eventHighlights, setEventHighlights] = useState<PdfHighlight[]>([]);

  const resetForRun = useCallback(() => {
    setSelectedFindings([]);
    setPatientSelected(false);
    setSearchQuery("");
    setActiveMatchIndex(0);
    setActivePage(1);
    setPdfTextPages([]);
    setEventHighlights([]);
  }, []);

  const patient = openRun?.findings?.patient ?? null;
  const findings = openRun?.findings?.findings ?? [];
  const issues = openRun?.findings?.issues ?? [];
  const bundle = openRun?.bundle ?? undefined;
  const documentId = openRun?.findings?.source.document_id ?? null;

  const searchResult = useMemo(
    () => searchPdfAndFindings(searchQuery, pdfTextPages, findings),
    [searchQuery, pdfTextPages, findings],
  );

  // Jump to first match automatically whenever a non-empty search query yields matches.
  useEffect(() => {
    const first = searchResult.matches[0];
    if (searchQuery.trim() && first) {
      setActivePage(first.page);
    }
  }, [searchQuery, searchResult.matches]);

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
    if (!bundle) return [];
    if (patientSelected) {
      return bundleResources(bundle).filter((r) => r.resourceType === "Patient");
    }
    if (selectedFindings.length > 0) {
      return selectedFindings.flatMap((f) => fhirResourcesForFinding(f.finding_id, bundle));
    }
    if (searchResult.matchedFindingIds.size > 0) {
      return Array.from(searchResult.matchedFindingIds).flatMap((fid) =>
        fhirResourcesForFinding(fid, bundle),
      );
    }
    return fhirResourcesForPage(activePage, findings, bundle);
  }, [bundle, patientSelected, selectedFindings, searchResult.matchedFindingIds, activePage, findings]);

  const fhirContextLabel = patientSelected
    ? `Patient (${patient?.name ?? patient?.mrn ?? "Identity"})`
    : selectedFindings.length > 0
      ? selectedFindings.map((f) => f.label).join(", ")
      : searchResult.matchedFindingIds.size > 0
        ? `Search "${searchQuery.trim()}"`
        : `Page ${activePage}`;

  const selectFindings = useCallback((picked: Finding[]) => {
    setPatientSelected(false);
    setEventHighlights([]);
    setSelectedFindings(picked);
    const first = picked[0];
    if (first) {
      setActivePage(primaryPageOfFinding(first));
    }
  }, []);

  const selectPatient = useCallback(() => {
    setSelectedFindings([]);
    setEventHighlights([]);
    setPatientSelected(true);
    const firstPage = patient?.citations[0]?.page;
    if (firstPage) {
      setActivePage(firstPage);
    }
  }, [patient]);

  const highlightTimelineEvent = useCallback(
    (event: TimelineEvent) => {
      const finding =
        event.finding_id && event.sources.includes("run")
          ? findings.find((f) => f.finding_id === event.finding_id)
          : undefined;
      if (finding) {
        selectFindings([finding]);
        return;
      }
      setPatientSelected(false);
      setSelectedFindings([]);
      const nextHighlights: PdfHighlight[] = [];
      let firstPage: number | null = null;
      for (const cite of event.citations) {
        if (cite.page === null || (documentId && cite.document_id !== documentId)) {
          continue;
        }
        if (firstPage === null) firstPage = cite.page;
        for (const box of cite.bboxes) {
          const [x0, y0, x1, y1] = box;
          if (x0 !== undefined && y0 !== undefined && x1 !== undefined && y1 !== undefined) {
            nextHighlights.push({ page: cite.page, x0, y0, x1, y1, kind: "selected" });
          }
        }
      }
      setEventHighlights(nextHighlights);
      if (firstPage !== null) setActivePage(firstPage);
    },
    [documentId, findings, selectFindings],
  );

  const handleSearchChange = useCallback((q: string) => {
    setSearchQuery(q);
    setActiveMatchIndex(0);
  }, []);

  const jumpToMatch = useCallback(
    (idx: number) => {
      if (searchResult.matches.length === 0) return;
      const wrapped = (idx + searchResult.matches.length) % searchResult.matches.length;
      setActiveMatchIndex(wrapped);
      const match = searchResult.matches[wrapped];
      if (!match) return;
      setActivePage(match.page);
      if (match.findingId) {
        const found = findings.find((f) => f.finding_id === match.findingId);
        if (found) setSelectedFindings([found]);
      }
    },
    [findings, searchResult.matches],
  );

  const clearEventHighlights = useCallback(() => setEventHighlights([]), []);

  return {
    activePage,
    setActivePage,
    pdfPageCount,
    setPdfPageCount,
    setPdfTextPages,
    patient,
    findings,
    issues,
    bundle,
    documentId,
    patientSelected,
    selectedFindingIds,
    searchQuery,
    searchResult,
    activeMatchIndex,
    highlights,
    fhirResources,
    fhirContextLabel,
    resetForRun,
    selectFindings,
    selectPatient,
    highlightTimelineEvent,
    clearEventHighlights,
    handleSearchChange,
    jumpToMatch,
  };
}

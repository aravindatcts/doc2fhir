import type { Finding } from "../types/contracts";
import { highlightsForFinding, normalizeText, type PdfHighlight } from "./highlighting";

export interface PdfTextItemBox {
  str: string;
  x0: number;
  y0: number;
  x1: number;
  y1: number;
}

export interface PageTextIndex {
  page: number;
  fullText: string;
  items: PdfTextItemBox[];
}

export interface SearchMatch {
  page: number;
  snippet: string;
  highlights: PdfHighlight[];
  findingId?: string;
}

export interface SearchResult {
  query: string;
  matches: SearchMatch[];
  matchedFindingIds: Set<string>;
  pdfHighlights: PdfHighlight[];
}

export function searchPdfAndFindings(
  rawQuery: string,
  pdfPages: PageTextIndex[],
  findings: Finding[],
): SearchResult {
  const query = normalizeText(rawQuery);
  const matchedFindingIds = new Set<string>();
  if (!query) {
    return { query: "", matches: [], matchedFindingIds, pdfHighlights: [] };
  }

  const matches: SearchMatch[] = [];
  const pdfHighlights: PdfHighlight[] = [];

  // 1. Match against extracted findings (exact BBox citations)
  for (const f of findings) {
    const searchable = normalizeText(
      [
        f.label,
        f.value_text ?? "",
        f.unit ?? "",
        f.code?.code ?? "",
        f.code?.display ?? "",
        ...f.citations.map((c) => c.quote),
      ].join(" "),
    );
    if (searchable.includes(query)) {
      matchedFindingIds.add(f.finding_id);
      const hs = highlightsForFinding(f, "search");
      pdfHighlights.push(...hs);
      matches.push({
        page: f.citations[0]?.page ?? 1,
        snippet: f.citations[0]?.quote ?? f.label,
        highlights: hs,
        findingId: f.finding_id,
      });
    }
  }

  // 2. Match against raw PDF text-layer items (catches narrative prose not in findings)
  for (const pageIdx of pdfPages) {
    for (const item of pageIdx.items) {
      if (normalizeText(item.str).includes(query)) {
        const box: PdfHighlight = {
          page: pageIdx.page,
          x0: item.x0,
          y0: item.y0,
          x1: item.x1,
          y1: item.y1,
          kind: "search",
        };
        pdfHighlights.push(box);
        const alreadyCoveredByFinding = matches.some(
          (m) => m.page === pageIdx.page && m.findingId !== undefined && normalizeText(m.snippet).includes(query),
        );
        if (!alreadyCoveredByFinding) {
          matches.push({
            page: pageIdx.page,
            snippet: item.str,
            highlights: [box],
          });
        }
      }
    }
  }

  matches.sort((a, b) => a.page - b.page);
  return { query, matches, matchedFindingIds, pdfHighlights };
}

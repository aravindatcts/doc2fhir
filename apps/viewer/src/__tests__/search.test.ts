import { describe, expect, it } from "vitest";
import { searchPdfAndFindings, type PageTextIndex } from "../lib/search";
import type { Finding } from "../types/contracts";

const FINDINGS: Finding[] = [
  {
    finding_id: "f-lac",
    kind: "lab",
    label: "Lactate",
    value: 4.2,
    value_text: "4.2",
    unit: "mmol/L",
    polarity: "affirmed",
    experiencer: "patient",
    certainty: "certain",
    citations: [
      {
        document_id: "0".repeat(64),
        page: 2,
        char_start: 0,
        char_end: 18,
        quote: "Lactate 4.2 mmol/L",
        bboxes: [{ x0: 0.1, y0: 0.2, x1: 0.3, y1: 0.22 }],
        channel: "rules",
        grounding_status: "exact",
        grounding_score: 1.0,
      },
    ],
    reconciliation_status: "confirmed_both",
    status: "accepted",
    attributes: {},
  },
];

const PDF_PAGES: PageTextIndex[] = [
  {
    page: 1,
    fullText: "Emergency Department Note: Septic shock",
    items: [{ str: "Septic shock", x0: 0.1, y0: 0.3, x1: 0.25, y1: 0.33 }],
  },
  {
    page: 2,
    fullText: "Lactate 4.2 mmol/L",
    items: [{ str: "Lactate 4.2 mmol/L", x0: 0.1, y0: 0.2, x1: 0.3, y1: 0.22 }],
  },
];

describe("bidirectional PDF and findings search", () => {
  it("matches findings and produces PDF search highlights", () => {
    const res = searchPdfAndFindings("lactate", PDF_PAGES, FINDINGS);
    expect(res.matchedFindingIds.has("f-lac")).toBe(true);
    expect(res.matches.length).toBeGreaterThan(0);
    expect(res.matches[0]?.page).toBe(2);
    expect(res.pdfHighlights.some((h) => h.kind === "search" && h.page === 2)).toBe(true);
  });

  it("matches raw PDF narrative text even without an extracted finding", () => {
    const res = searchPdfAndFindings("septic shock", PDF_PAGES, FINDINGS);
    expect(res.matchedFindingIds.size).toBe(0);
    expect(res.matches).toHaveLength(1);
    expect(res.matches[0]?.page).toBe(1);
  });
});

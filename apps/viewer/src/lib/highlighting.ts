import type { FhirBundle, FhirResource, Finding } from "../types/contracts";

export interface PdfHighlight {
  page: number;
  x0: number;
  y0: number;
  x1: number;
  y1: number;
  kind: "selected" | "search";
  findingId?: string;
}

export function normalizeText(text: string): string {
  return text.replace(/\s+/g, " ").trim().toLowerCase();
}

export function highlightsForFinding(
  finding: Finding,
  kind: PdfHighlight["kind"] = "selected",
): PdfHighlight[] {
  return finding.citations.flatMap((c) =>
    c.bboxes.map((box) => ({
      page: c.page,
      x0: box.x0,
      y0: box.y0,
      x1: box.x1,
      y1: box.y1,
      kind,
      findingId: finding.finding_id,
    })),
  );
}

export function highlightsForFindings(
  findings: Finding[],
  kind: PdfHighlight["kind"] = "selected",
): PdfHighlight[] {
  return findings.flatMap((f) => highlightsForFinding(f, kind));
}

export function findFindingsForSelectedText(
  selectedText: string,
  findings: Finding[],
  activePage?: number,
): Finding[] {
  const query = normalizeText(selectedText);
  if (query.length < 2) {
    return [];
  }
  const matches = findings.filter((f) => {
    const fields = [
      f.label,
      f.value_text ?? "",
      f.unit ?? "",
      f.code?.code ?? "",
      f.code?.display ?? "",
      ...f.citations.map((c) => c.quote),
    ].map(normalizeText);
    return fields.some((field) => field && (field.includes(query) || query.includes(field)));
  });

  if (activePage !== undefined) {
    const onPage = matches.filter((f) => f.citations.some((c) => c.page === activePage));
    if (onPage.length > 0) {
      return onPage;
    }
  }
  return matches;
}

export function primaryPageOfFinding(finding: Finding): number {
  return finding.citations[0]?.page ?? 1;
}

export function bundleResources(bundle?: FhirBundle): FhirResource[] {
  if (!bundle?.entry) {
    return [];
  }
  return bundle.entry
    .map((e) => e.resource)
    .filter((r): r is FhirResource => Boolean(r && r.resourceType));
}

export function fhirResourcesForFinding(
  findingId: string,
  bundle?: FhirBundle,
): FhirResource[] {
  const all = bundleResources(bundle);
  const expectedId = `d2f-${findingId}`;
  const primaries = all.filter(
    (r) =>
      r.id === expectedId ||
      r.identifier?.some((ident) => ident.value === findingId),
  );
  if (primaries.length === 0) {
    return [];
  }
  const primaryRefs = new Set(
    primaries
      .filter((r) => r.id)
      .map((r) => `${r.resourceType}/${r.id}`),
  );
  const provenances = all.filter(
    (r) =>
      r.resourceType === "Provenance" &&
      r.target?.some((t) => t.reference && primaryRefs.has(t.reference)),
  );
  return [...primaries, ...provenances];
}

export function fhirResourcesForPage(
  page: number,
  findings: Finding[],
  bundle?: FhirBundle,
): FhirResource[] {
  const pageFindingIds = findings
    .filter((f) => f.citations.some((c) => c.page === page))
    .map((f) => f.finding_id);
  const seen = new Set<string>();
  const out: FhirResource[] = [];
  for (const fid of pageFindingIds) {
    for (const res of fhirResourcesForFinding(fid, bundle)) {
      const key = `${res.resourceType}/${res.id ?? ""}`;
      if (!seen.has(key)) {
        seen.add(key);
        out.push(res);
      }
    }
  }
  if (out.length === 0) {
    // Show Patient / DocumentReference context when no findings are converted on this page.
    return bundleResources(bundle).filter(
      (r) => r.resourceType === "Patient" || r.resourceType === "DocumentReference",
    );
  }
  return out;
}

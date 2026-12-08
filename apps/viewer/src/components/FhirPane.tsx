import { lazy, Suspense, useMemo, useState } from "react";
import { buildFhirGraph, defaultGraphScope, type GraphScope } from "../lib/fhirGraph";
import { bundleResources } from "../lib/highlighting";
import { CodeIcon, DownloadIcon, HubIcon, ListAltIcon } from "../shared/ui/Icons";
import type { FhirBundle, FhirResource, Finding } from "../types/contracts";

const LazyFhirGraph = lazy(() => import("./FhirGraph"));

type FhirTab = "summary" | "graph" | "json";

interface FhirPaneProps {
  resources: FhirResource[];
  contextLabel: string;
  bundle?: FhirBundle;
  findings: Finding[];
  activePage: number;
  pageCount: number;
  selectedFindingIds: Set<string>;
  patientSelected: boolean;
  onSelectFindingId: (findingId: string) => void;
  onSelectPatient: () => void;
}

function resourceCodingSummary(r: FhirResource): { code: string | null; label: string; value: string | null } {
  const codeObj = r.code as
    | { text?: string; coding?: Array<{ system?: string; code?: string; display?: string }> }
    | undefined;
  const firstCoding = codeObj?.coding?.[0];
  const label = codeObj?.text || firstCoding?.display || r.resourceType;
  const code = firstCoding?.code ?? null;

  const qty = r.valueQuantity as { value?: number; unit?: string } | undefined;
  if (qty && qty.value !== undefined) {
    return { code, label, value: `${qty.value}${qty.unit ? ` ${qty.unit}` : ""}` };
  }
  if (typeof r.valueString === "string") {
    return { code, label, value: r.valueString };
  }
  if (r.resourceType === "Patient") {
    const names = r.name as Array<{ text?: string }> | undefined;
    return { code: null, label: names?.[0]?.text ?? "Patient", value: null };
  }
  return { code, label, value: null };
}

function resourceEffectiveTime(r: FhirResource): string | null {
  for (const field of ["effectiveDateTime", "onsetDateTime", "performedDateTime", "date", "recorded"]) {
    const val = r[field];
    if (typeof val === "string" && val.trim()) return val;
  }
  return null;
}

function resourcePage(r: FhirResource): number | null {
  const src = r.meta?.source;
  if (!src) return null;
  const m = /:page:(\d+):/.exec(src);
  return m ? Number(m[1]) : null;
}

function resourceStatus(r: FhirResource): string {
  if (typeof r.status === "string" && r.status) return r.status;
  const cs = r.clinicalStatus as { coding?: Array<{ code?: string }> } | undefined;
  if (cs?.coding?.[0]?.code) return cs.coding[0].code;
  return "final";
}

function findingIdForResource(r: FhirResource, findingIds: Set<string>): string | null {
  for (const ident of r.identifier ?? []) {
    if (ident.value && findingIds.has(ident.value)) return ident.value;
  }
  if (r.id?.startsWith("d2f-")) {
    const candidate = r.id.slice(4);
    if (findingIds.has(candidate)) return candidate;
  }
  return null;
}

export function FhirPane({
  resources,
  contextLabel,
  bundle,
  findings,
  activePage,
  pageCount,
  selectedFindingIds,
  patientSelected,
  onSelectFindingId,
  onSelectPatient,
}: FhirPaneProps) {
  const [tab, setTab] = useState<FhirTab>("summary");
  const [scope, setScope] = useState<GraphScope>(() => defaultGraphScope(pageCount, bundle));
  const [selectedIndex, setSelectedIndex] = useState(0);
  const [inspectedResource, setInspectedResource] = useState<FhirResource | null>(null);
  const [copied, setCopied] = useState(false);

  const allBundleResources = useMemo(() => bundleResources(bundle), [bundle]);
  const findingIdSet = useMemo(() => new Set(findings.map((f) => f.finding_id)), [findings]);

  const displayedResources = useMemo(() => {
    if (scope === "full" && allBundleResources.length > 0) {
      return allBundleResources.filter((r) => r.resourceType !== "Provenance");
    }
    return resources;
  }, [scope, allBundleResources, resources]);

  const graphStats = useMemo(() => {
    const res = buildFhirGraph(bundle, findings, {
      scope,
      activePage,
      selectedFindingIds,
      patientSelected,
    });
    return { nodes: res.nodes.length, edges: res.edges.length };
  }, [bundle, findings, scope, activePage, selectedFindingIds, patientSelected]);

  const safeIndex = Math.min(selectedIndex, Math.max(0, displayedResources.length - 1));
  const activeResource = inspectedResource ?? displayedResources[safeIndex] ?? resources[0] ?? null;

  const handleSelectRow = (r: FhirResource, idx: number) => {
    setSelectedIndex(idx);
    setInspectedResource(r);
    const fid = findingIdForResource(r, findingIdSet);
    if (fid) {
      onSelectFindingId(fid);
    } else if (r.resourceType === "Patient") {
      onSelectPatient();
    }
  };

  const handleExportBundle = () => {
    if (!bundle) return;
    const blob = new Blob([JSON.stringify(bundle, null, 2)], { type: "application/fhir+json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "fhir-r4-bundle.json";
    a.click();
    URL.revokeObjectURL(url);
  };

  const handleCopyJson = async () => {
    if (!activeResource || !navigator.clipboard) return;
    try {
      await navigator.clipboard.writeText(JSON.stringify(activeResource, null, 2));
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    } catch {
      // Clipboard may be unavailable in restricted contexts.
    }
  };

  const activeMeta = activeResource ? resourceCodingSummary(activeResource) : null;
  const activeTime = activeResource ? resourceEffectiveTime(activeResource) : null;
  const activeResPage = activeResource ? resourcePage(activeResource) : null;

  return (
    <section className="fhir-explorer" aria-label="FHIR R4 Data Explorer" data-testid="fhir-explorer">
      {/* Header & Controls Card */}
      <div className="m3-card fhir-header-card">
        <div className="fhir-header-top">
          <div className="fhir-header-titles">
            <div className="fhir-title-row">
              <h1 className="m3-headline-lg">FHIR R4 Resources</h1>
              <span className="m3-badge m3-badge-success tabular-nums" data-testid="fhir-graph-stats">
                {graphStats.nodes} nodes · {graphStats.edges} links
              </span>
            </div>
            <p className="m3-body-sm m3-muted">
              {scope === "full"
                ? `Full PDF (${displayedResources.length} clinical resources) · Linked to DocumentReference`
                : `${contextLabel} (${displayedResources.length} resources) · Linked to DocumentReference page ${activePage}`}
            </p>
          </div>

          <div role="tablist" aria-label="FHIR resource scope" className="seg-track seg-track-sm">
            <button
              type="button"
              role="tab"
              aria-selected={scope === "page"}
              className={`seg-tab seg-tab-sm${scope === "page" ? " is-active" : ""}`}
              onClick={() => {
                setScope("page");
                setInspectedResource(null);
              }}
            >
              Page {activePage}
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={scope === "full"}
              className={`seg-tab seg-tab-sm${scope === "full" ? " is-active" : ""}`}
              onClick={() => {
                setScope("full");
                setInspectedResource(null);
              }}
            >
              Full PDF ({allBundleResources.length})
            </button>
          </div>
        </div>

        <div className="fhir-header-bottom">
          <div role="tablist" aria-label="FHIR R4 view mode" className="seg-track">
            <button
              type="button"
              role="tab"
              aria-selected={tab === "summary"}
              className={`seg-tab${tab === "summary" ? " is-active" : ""}`}
              onClick={() => setTab("summary")}
            >
              <ListAltIcon />
              <span>Summary</span>
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={tab === "graph"}
              className={`seg-tab${tab === "graph" ? " is-active" : ""}`}
              onClick={() => setTab("graph")}
            >
              <HubIcon />
              <span>Provenance Graph</span>
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={tab === "json"}
              className={`seg-tab${tab === "json" ? " is-active" : ""}`}
              onClick={() => setTab("json")}
            >
              <CodeIcon />
              <span>Raw JSON</span>
            </button>
          </div>

          {bundle && (
            <button
              type="button"
              className="m3-primary-pill"
              onClick={handleExportBundle}
              title="Download FHIR R4 Bundle JSON locally (read-only)"
            >
              <DownloadIcon />
              <span>Export Bundle</span>
            </button>
          )}
        </div>
      </div>

      {/* Main Sub-view Body */}
      <div className="fhir-explorer-body" role="tabpanel">
        {tab === "graph" ? (
          <div className="fhir-graph-stack">
            <article className="m3-card fhir-graph-card">
              <Suspense fallback={<div className="empty-state">Loading FHIR provenance graph…</div>}>
                <LazyFhirGraph
                  bundle={bundle}
                  findings={findings}
                  activePage={activePage}
                  pageCount={pageCount}
                  selectedFindingIds={selectedFindingIds}
                  patientSelected={patientSelected}
                  scope={scope}
                  onSelectFindingId={onSelectFindingId}
                  onSelectPatient={onSelectPatient}
                  onSelectResource={(res) => setInspectedResource(res)}
                />
              </Suspense>
            </article>

            {activeResource && activeMeta && (
              <article className="m3-card fhir-inspector-card" data-testid="fhir-inspector-card">
                <div className="fhir-inspector-head">
                  <div className="fhir-inspector-title">
                    <span className="m3-pill-mono">{activeResource.resourceType}</span>
                    <h2 className="m3-title-md">
                      {activeMeta.label}
                      {activeMeta.value ? ` · ${activeMeta.value}` : ""}
                    </h2>
                  </div>
                  <span className="m3-mono-sm m3-muted tabular-nums">
                    id: {activeResource.id ?? "(no id)"}
                  </span>
                </div>
                <div className="fhir-inspector-grid">
                  <div className="fhir-inspector-field">
                    <span className="m3-label-sm m3-muted">Code</span>
                    <span className="m3-mono-sm">
                      {activeMeta.code ? `${activeMeta.code} · ${activeMeta.label}` : activeMeta.label}
                    </span>
                  </div>
                  <div className="fhir-inspector-field">
                    <span className="m3-label-sm m3-muted">Effective Time</span>
                    <span className="m3-mono-sm tabular-nums">{activeTime ?? "Not stated"}</span>
                  </div>
                  <div className="fhir-inspector-field">
                    <span className="m3-label-sm m3-muted">Provenance</span>
                    <span className="m3-mono-sm m3-primary-text">
                      {activeResPage ? `Page ${activeResPage}` : "Document-level"}
                      {activeResource.extension?.length
                        ? ` · ${activeResource.extension.length} ext`
                        : ""}
                    </span>
                  </div>
                </div>
              </article>
            )}
          </div>
        ) : displayedResources.length === 0 ? (
          <div className="m3-card empty-state">
            Select an extracted finding (or switch to Full PDF scope) to inspect FHIR R4 resources and citations.
          </div>
        ) : tab === "summary" ? (
          <div className="m3-table-wrap" data-testid="fhir-summary">
            <table className="m3-table" aria-label="FHIR R4 resource summary">
              <thead>
                <tr>
                  <th scope="col">Resource</th>
                  <th scope="col">Coding &amp; Value</th>
                  <th scope="col">Status</th>
                  <th scope="col" className="text-right">
                    Page
                  </th>
                </tr>
              </thead>
              <tbody>
                {displayedResources.map((r, idx) => {
                  const info = resourceCodingSummary(r);
                  const pg = resourcePage(r);
                  const isActive =
                    activeResource?.resourceType === r.resourceType &&
                    activeResource?.id === r.id &&
                    idx === safeIndex;
                  return (
                    <tr
                      key={`${r.resourceType}-${r.id ?? idx}-${idx}`}
                      className={isActive ? "is-selected" : undefined}
                      onClick={() => handleSelectRow(r, idx)}
                    >
                      <td className="m3-mono-sm m3-primary-text">
                        {r.resourceType}/{r.id ?? idx}
                      </td>
                      <td className="m3-body-sm tabular-nums">
                        {info.label}
                        {info.value ? ` · ${info.value}` : ""}
                        {info.code ? <span className="m3-muted"> ({info.code})</span> : null}
                      </td>
                      <td>
                        <span className="m3-badge m3-badge-success">{resourceStatus(r)}</span>
                      </td>
                      <td className="text-right m3-mono-sm m3-muted tabular-nums">
                        {pg ? `p.${pg}` : "—"}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="fhir-json-stack">
            <div className="fhir-json-bar">
              <div className="fhir-resource-pills">
                {displayedResources.slice(0, 24).map((r, idx) => (
                  <button
                    key={`${r.resourceType}-${r.id ?? idx}-${idx}`}
                    type="button"
                    className={idx === safeIndex ? "pill is-active" : "pill"}
                    onClick={() => {
                      setSelectedIndex(idx);
                      setInspectedResource(r);
                    }}
                  >
                    {r.resourceType}/{r.id ?? idx}
                  </button>
                ))}
              </div>
              <button type="button" className="pill-btn" onClick={() => void handleCopyJson()}>
                {copied ? "Copied" : "Copy JSON"}
              </button>
            </div>
            {activeResource && (
              <pre className="fhir-json-light" data-testid="fhir-raw-json">
                {JSON.stringify(activeResource, null, 2)}
              </pre>
            )}
          </div>
        )}
      </div>
    </section>
  );
}

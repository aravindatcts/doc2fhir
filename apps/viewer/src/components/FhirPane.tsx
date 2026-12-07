import { lazy, Suspense, useEffect, useRef, useState } from "react";
import type { FhirBundle, FhirResource, Finding } from "../types/contracts";

const LazyFhirGraph = lazy(() => import("./FhirGraph"));

type FhirTab = "summary" | "graph" | "json";
const FHIR_TABS: readonly { id: FhirTab; label: string }[] = [
  { id: "summary", label: "Summary" },
  { id: "graph", label: "Graph" },
  { id: "json", label: "Raw JSON" },
];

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

const MIN_HEIGHT_PX = 140;
const DEFAULT_HEIGHT_PX = 280;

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
  const [collapsed, setCollapsed] = useState(false);
  const [heightPx, setHeightPx] = useState(DEFAULT_HEIGHT_PX);
  const [tab, setTab] = useState<FhirTab>("summary");
  const [selectedIndex, setSelectedIndex] = useState(0);
  const dragStartRef = useRef<{ startY: number; startHeight: number } | null>(null);
  const dragCleanupRef = useRef<(() => void) | null>(null);

  useEffect(() => {
    return () => {
      dragCleanupRef.current?.();
      dragCleanupRef.current = null;
    };
  }, []);

  const safeIndex = Math.min(selectedIndex, Math.max(0, resources.length - 1));
  const activeResource = resources[safeIndex];

  const clampHeight = (h: number) => {
    const maxPx = Math.max(MIN_HEIGHT_PX + 120, Math.floor(window.innerHeight * 0.72));
    return Math.min(maxPx, Math.max(MIN_HEIGHT_PX, h));
  };

  const handleResizePointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if (collapsed) setCollapsed(false);
    dragCleanupRef.current?.();
    dragStartRef.current = { startY: e.clientY, startHeight: heightPx };
    const onMove = (ev: PointerEvent) => {
      if (!dragStartRef.current) return;
      const delta = dragStartRef.current.startY - ev.clientY;
      setHeightPx(clampHeight(dragStartRef.current.startHeight + delta));
    };
    const cleanup = () => {
      dragStartRef.current = null;
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", cleanup);
      dragCleanupRef.current = null;
    };
    dragCleanupRef.current = cleanup;
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", cleanup);
  };

  const handleResizeKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    if (e.key === "ArrowUp") {
      e.preventDefault();
      setCollapsed(false);
      setHeightPx((h) => clampHeight(h + 24));
    } else if (e.key === "ArrowDown") {
      e.preventDefault();
      setHeightPx((h) => clampHeight(h - 24));
    }
  };

  return (
    <section
      className={`fhir-pane ${collapsed ? "is-collapsed" : ""}`}
      style={collapsed ? undefined : { height: `${heightPx}px` }}
      aria-label="FHIR Resource Inspector"
    >
      <div
        className="fhir-resize-handle"
        role="separator"
        aria-orientation="horizontal"
        aria-label="Resize FHIR panel"
        tabIndex={0}
        data-testid="fhir-resize-handle"
        onPointerDown={handleResizePointerDown}
        onKeyDown={handleResizeKeyDown}
      />

      <div className="pane-header fhir-header">
        <div className="fhir-title-group">
          <button
            type="button"
            className="collapse-btn"
            onClick={() => setCollapsed((c) => !c)}
            aria-label={collapsed ? "Expand FHIR panel" : "Collapse FHIR panel"}
          >
            {collapsed ? "▲" : "▼"}
          </button>
          <span className="pane-title">
            FHIR R4 Resources — {contextLabel} ({resources.length})
          </span>
        </div>

        {!collapsed && (
          <div
            className="fhir-tabs"
            role="tablist"
            aria-label="FHIR inspector views"
            onKeyDown={(e) => {
              if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
              e.preventDefault();
              const idx = FHIR_TABS.findIndex((t) => t.id === tab);
              const step = e.key === "ArrowRight" ? 1 : -1;
              const next = FHIR_TABS[(idx + step + FHIR_TABS.length) % FHIR_TABS.length];
              if (next) setTab(next.id);
            }}
          >
            {FHIR_TABS.map((t) => (
              <button
                key={t.id}
                type="button"
                role="tab"
                aria-selected={tab === t.id}
                className={tab === t.id ? "is-active" : ""}
                onClick={() => setTab(t.id)}
              >
                {t.label}
              </button>
            ))}
          </div>
        )}
      </div>

      {!collapsed && (
        <div className={`fhir-body ${tab === "graph" ? "is-graph" : ""}`} role="tabpanel">
          {tab === "graph" ? (
            <Suspense fallback={<div className="empty-state">Loading FHIR graph…</div>}>
              <LazyFhirGraph
                bundle={bundle}
                findings={findings}
                activePage={activePage}
                pageCount={pageCount}
                selectedFindingIds={selectedFindingIds}
                patientSelected={patientSelected}
                onSelectFindingId={onSelectFindingId}
                onSelectPatient={onSelectPatient}
              />
            </Suspense>
          ) : resources.length === 0 ? (
            <div className="empty-state">
              Select an extracted finding (or upload a PDF) to inspect its FHIR R4 resources and citations.
            </div>
          ) : (
            <>
              <div className="fhir-resource-pills">
                {resources.map((r, idx) => (
                  <button
                    key={`${r.resourceType}-${r.id ?? idx}`}
                    type="button"
                    className={idx === safeIndex ? "pill is-active" : "pill"}
                    onClick={() => setSelectedIndex(idx)}
                  >
                    {r.resourceType}/{r.id ?? idx}
                  </button>
                ))}
              </div>

              {activeResource && tab === "summary" && (
                <div className="fhir-summary" data-testid="fhir-summary">
                  <div className="fhir-kv">
                    <span>Resource</span>
                    <code>
                      {activeResource.resourceType}/{activeResource.id ?? "(no id)"}
                    </code>
                  </div>
                  {activeResource.meta?.source && (
                    <div className="fhir-kv">
                      <span>meta.source</span>
                      <code>{activeResource.meta.source}</code>
                    </div>
                  )}
                  {activeResource.meta?.tag && activeResource.meta.tag.length > 0 && (
                    <div className="fhir-kv">
                      <span>meta.tag</span>
                      <div className="tag-list">
                        {activeResource.meta.tag.map((t, i) => (
                          <span key={`${t.system}-${t.code}-${i}`} className="badge badge-kind">
                            {t.code}
                          </span>
                        ))}
                      </div>
                    </div>
                  )}
                  {activeResource.extension && activeResource.extension.length > 0 && (
                    <div className="fhir-kv">
                      <span>Citations</span>
                      <code>{activeResource.extension.length} extension(s) attached</code>
                    </div>
                  )}
                </div>
              )}

              {activeResource && tab === "json" && (
                <pre className="fhir-json" data-testid="fhir-raw-json">
                  {JSON.stringify(activeResource, null, 2)}
                </pre>
              )}
            </>
          )}
        </div>
      )}
    </section>
  );
}

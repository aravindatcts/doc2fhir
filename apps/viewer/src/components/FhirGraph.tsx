import { useEffect, useMemo, useState } from "react";
import { Background, Controls, MiniMap, ReactFlow, type NodeMouseHandler } from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import {
  buildFhirGraph,
  defaultGraphScope,
  type FhirGraphNodeData,
  type GraphScope,
} from "../lib/fhirGraph";
import type { FhirBundle, Finding } from "../types/contracts";

interface FhirGraphProps {
  bundle?: FhirBundle;
  findings: Finding[];
  activePage: number;
  pageCount: number;
  selectedFindingIds: Set<string>;
  patientSelected: boolean;
  onSelectFindingId: (findingId: string) => void;
  onSelectPatient: () => void;
}

export function FhirGraph({
  bundle,
  findings,
  activePage,
  pageCount,
  selectedFindingIds,
  patientSelected,
  onSelectFindingId,
  onSelectPatient,
}: FhirGraphProps) {
  const recommendedScope = useMemo(
    () => defaultGraphScope(pageCount, bundle),
    [pageCount, bundle],
  );
  const [scope, setScope] = useState<GraphScope>(recommendedScope);

  // Reset default scope whenever a new bundle/PDF loads (small -> full, large -> page).
  useEffect(() => {
    setScope(recommendedScope);
  }, [recommendedScope]);

  const { nodes, edges } = useMemo(
    () =>
      buildFhirGraph(bundle, findings, {
        scope,
        activePage,
        selectedFindingIds,
        patientSelected,
      }),
    [bundle, findings, scope, activePage, selectedFindingIds, patientSelected],
  );

  const handleNodeClick: NodeMouseHandler = (_evt, node) => {
    const data = node.data as FhirGraphNodeData | undefined;
    if (!data) return;
    if (data.findingId) {
      onSelectFindingId(data.findingId);
    } else if (data.resourceType === "Patient") {
      onSelectPatient();
    }
  };

  if (!bundle || nodes.length === 0) {
    return (
      <div className="empty-state">
        No FHIR resources available to graph{scope === "page" ? ` on page ${activePage}` : ""}.
      </div>
    );
  }

  return (
    <div className="fhir-graph-wrapper" data-testid="fhir-graph-view">
      <div className="fhir-graph-toolbar">
        <div className="graph-scope-group">
          <button
            type="button"
            className={scope === "full" ? "pill is-active" : "pill"}
            onClick={() => setScope("full")}
          >
            Full PDF
          </button>
          <button
            type="button"
            className={scope === "page" ? "pill is-active" : "pill"}
            onClick={() => setScope("page")}
          >
            Page {activePage}
          </button>
        </div>

        <span className="graph-stats">
          {nodes.length} nodes · {edges.length} links
        </span>
      </div>

      <div className="fhir-graph-canvas">
        <ReactFlow
          nodes={nodes}
          edges={edges}
          onNodeClick={handleNodeClick}
          fitView
          fitViewOptions={{ padding: 0.2 }}
          nodesConnectable={false}
          proOptions={{ hideAttribution: true }}
        >
          <Background gap={18} size={1} color="#e2e8f0" />
          <Controls showInteractive={false} />
          <MiniMap pannable zoomable />
        </ReactFlow>
      </div>
    </div>
  );
}

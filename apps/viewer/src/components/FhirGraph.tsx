import { useEffect, useMemo, useState } from "react";
import { Background, Controls, MiniMap, ReactFlow, type NodeMouseHandler } from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import {
  buildFhirGraph,
  defaultGraphScope,
  type FhirGraphNodeData,
  type GraphScope,
} from "../lib/fhirGraph";
import type { FhirBundle, FhirResource, Finding } from "../types/contracts";

interface FhirGraphProps {
  bundle?: FhirBundle;
  findings: Finding[];
  activePage: number;
  pageCount: number;
  selectedFindingIds: Set<string>;
  patientSelected: boolean;
  scope?: GraphScope;
  onSelectFindingId: (findingId: string) => void;
  onSelectPatient: () => void;
  onSelectResource?: (resource: FhirResource) => void;
}

function isFhirGraphNodeData(value: unknown): value is FhirGraphNodeData {
  return (
    typeof value === "object" &&
    value !== null &&
    "resourceType" in value &&
    typeof (value as { resourceType?: unknown }).resourceType === "string"
  );
}

export function FhirGraph({
  bundle,
  findings,
  activePage,
  pageCount,
  selectedFindingIds,
  patientSelected,
  scope: controlledScope,
  onSelectFindingId,
  onSelectPatient,
  onSelectResource,
}: FhirGraphProps) {
  const recommendedScope = useMemo(
    () => defaultGraphScope(pageCount, bundle),
    [pageCount, bundle],
  );
  const [internalScope, setInternalScope] = useState<GraphScope>(recommendedScope);
  const scope = controlledScope ?? internalScope;

  useEffect(() => {
    setInternalScope(recommendedScope);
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
    if (!isFhirGraphNodeData(node.data)) return;
    onSelectResource?.(node.data.resource);
    if (node.data.findingId) {
      onSelectFindingId(node.data.findingId);
    } else if (node.data.resourceType === "Patient") {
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
      {!controlledScope && (
        <div className="fhir-graph-toolbar">
          <div className="graph-scope-group">
            <button
              type="button"
              className={scope === "full" ? "pill is-active" : "pill"}
              onClick={() => setInternalScope("full")}
            >
              Full PDF
            </button>
            <button
              type="button"
              className={scope === "page" ? "pill is-active" : "pill"}
              onClick={() => setInternalScope("page")}
            >
              Page {activePage}
            </button>
          </div>

          <span className="graph-stats">
            {nodes.length} nodes · {edges.length} links
          </span>
        </div>
      )}

      <div className="fhir-graph-canvas fhir-graph-light">
        <ReactFlow
          key={`${scope}-${activePage}`}
          style={{ background: "#F1F3FE" }}
          nodes={nodes}
          edges={edges}
          onNodeClick={handleNodeClick}
          fitView
          fitViewOptions={{ padding: 0.2 }}
          nodesConnectable={false}
          proOptions={{ hideAttribution: true }}
        >
          <Background gap={18} size={1} color="#C1C6D7" />
          <Controls showInteractive={false} />
          {nodes.length > 12 && (
            <MiniMap
              pannable
              zoomable
              maskColor="rgba(241, 243, 254, 0.72)"
              nodeColor={(n) => {
                const bg = n.style?.background;
                return typeof bg === "string" ? bg : "#FFFFFF";
              }}
            />
          )}
        </ReactFlow>
      </div>
    </div>
  );
}

export default FhirGraph;

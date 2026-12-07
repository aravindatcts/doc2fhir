import { MarkerType, Position, type Edge, type Node } from "@xyflow/react";
import type { FhirBundle, FhirResource, Finding } from "../types/contracts";
import { bundleResources } from "./highlighting";

export type GraphScope = "full" | "page";

export const SMALL_FILE_MAX_PAGES = 5;
export const SMALL_FILE_MAX_CLINICAL_RESOURCES = 40;

export interface FhirGraphNodeData extends Record<string, unknown> {
  ref: string;
  resourceType: string;
  title: string;
  subtitle: string;
  findingId?: string;
  page?: number;
  selected: boolean;
  resource: FhirResource;
}

export interface BuildFhirGraphOptions {
  scope: GraphScope;
  activePage: number;
  selectedFindingIds: Set<string>;
  patientSelected: boolean;
}

export interface FhirGraphResult {
  nodes: Node<FhirGraphNodeData>[];
  edges: Edge[];
  totalResources: number;
}

interface RawEdge {
  source: string;
  target: string;
  label: string;
  secondary?: boolean;
}

export function defaultGraphScope(pageCount: number, bundle?: FhirBundle): GraphScope {
  const nonProv = bundleResources(bundle).filter((r) => r.resourceType !== "Provenance").length;
  if (pageCount <= SMALL_FILE_MAX_PAGES && nonProv <= SMALL_FILE_MAX_CLINICAL_RESOURCES) {
    return "full";
  }
  return "page";
}

function refKey(r: FhirResource, fallbackIdx: number): string {
  return `${r.resourceType}/${r.id ?? `anon-${fallbackIdx}`}`;
}

function pageFromMetaSource(r: FhirResource): number | undefined {
  const src = r.meta?.source;
  if (!src) return undefined;
  const m = /:page:(\d+):/.exec(src);
  return m ? Number(m[1]) : undefined;
}

function findingIdOfResource(r: FhirResource, findingById: Map<string, Finding>): string | undefined {
  for (const ident of r.identifier ?? []) {
    if (ident.value && findingById.has(ident.value)) {
      return ident.value;
    }
  }
  if (r.id?.startsWith("d2f-")) {
    const candidate = r.id.slice(4);
    if (findingById.has(candidate)) {
      return candidate;
    }
  }
  return undefined;
}

function resourceDisplay(r: FhirResource, finding?: Finding): { title: string; subtitle: string } {
  if (finding) {
    const val = finding.value_text ? `: ${finding.value_text}${finding.unit ? ` ${finding.unit}` : ""}` : "";
    const page = finding.citations[0]?.page;
    return {
      title: `${finding.label}${val}`,
      subtitle: `${r.resourceType}${page ? ` · p.${page}` : ""}`,
    };
  }
  if (r.resourceType === "Patient") {
    const names = r.name as Array<{ text?: string }> | undefined;
    return {
      title: names?.[0]?.text || r.id || "Patient",
      subtitle: "Patient",
    };
  }
  if (r.resourceType === "DocumentReference") {
    const desc = typeof r.description === "string" ? r.description : r.id || "Source PDF";
    return {
      title: desc,
      subtitle: "DocumentReference",
    };
  }
  const code = r.code as { text?: string; coding?: Array<{ display?: string; code?: string }> } | undefined;
  return {
    title: code?.text || code?.coding?.[0]?.display || r.id || r.resourceType,
    subtitle: r.resourceType,
  };
}

function outwardLabel(resourceType: string): string {
  if (resourceType === "DocumentReference") return "document";
  return resourceType.toLowerCase();
}

function extractEdges(r: FhirResource, resRef: string): RawEdge[] {
  const edges: RawEdge[] = [];
  const subject = r.subject as { reference?: string } | undefined;
  if (subject?.reference && subject.reference.startsWith("Patient/")) {
    // Orient clinical & document edges outward from Patient at the center.
    edges.push({
      source: subject.reference,
      target: resRef,
      label: outwardLabel(r.resourceType),
    });
  }

  const derivedFrom = r.derivedFrom as Array<{ reference?: string }> | undefined;
  for (const d of derivedFrom ?? []) {
    if (typeof d.reference === "string" && d.reference.includes("/")) {
      edges.push({ source: resRef, target: d.reference, label: "derivedFrom", secondary: true });
    }
  }

  const evidence = r.evidence as Array<{ detail?: Array<{ reference?: string }> }> | undefined;
  for (const ev of evidence ?? []) {
    for (const det of ev.detail ?? []) {
      if (typeof det.reference === "string" && det.reference.includes("/")) {
        edges.push({ source: resRef, target: det.reference, label: "evidence", secondary: true });
      }
    }
  }

  return edges;
}

function inwardHandlePosition(angleRad: number): Position {
  const cos = Math.cos(angleRad);
  const sin = Math.sin(angleRad);
  if (Math.abs(cos) >= Math.abs(sin)) {
    return cos >= 0 ? Position.Left : Position.Right;
  }
  return sin >= 0 ? Position.Top : Position.Bottom;
}

const TYPE_COLORS: Record<string, { bg: string; border: string; text: string }> = {
  Patient: { bg: "#ecfdf5", border: "#10b981", text: "#065f46" },
  DocumentReference: { bg: "#eff6ff", border: "#3b82f6", text: "#1e40af" },
  Observation: { bg: "#fefce8", border: "#eab308", text: "#854d0e" },
  Condition: { bg: "#fff1f2", border: "#f43f5e", text: "#9f1239" },
};

export function buildFhirGraph(
  bundle: FhirBundle | undefined,
  findings: Finding[],
  options: BuildFhirGraphOptions,
): FhirGraphResult {
  // Provenance is excluded from the graph view (still visible in Summary and Raw JSON).
  const nonProv = bundleResources(bundle).filter((r) => r.resourceType !== "Provenance");
  if (nonProv.length === 0) {
    return { nodes: [], edges: [], totalResources: 0 };
  }

  const findingById = new Map(findings.map((f) => [f.finding_id, f]));
  const refToResource = new Map<string, FhirResource>();
  const refToMeta = new Map<string, { findingId?: string; page?: number }>();
  const allEdges: RawEdge[] = [];

  nonProv.forEach((r, idx) => {
    const ref = refKey(r, idx);
    refToResource.set(ref, r);
    const findingId = findingIdOfResource(r, findingById);
    const finding = findingId ? findingById.get(findingId) : undefined;
    const page = finding?.citations[0]?.page ?? pageFromMetaSource(r);
    refToMeta.set(ref, { findingId, page });
    allEdges.push(...extractEdges(r, ref));
  });

  // Filter refs by scope (Patient & DocumentReference always included).
  const keptRefs = new Set<string>();
  for (const [ref, r] of refToResource) {
    if (r.resourceType === "Patient" || r.resourceType === "DocumentReference") {
      keptRefs.add(ref);
      continue;
    }
    if (options.scope === "full") {
      keptRefs.add(ref);
    } else {
      const meta = refToMeta.get(ref);
      if (
        meta?.page === options.activePage ||
        (meta?.findingId && options.selectedFindingIds.has(meta.findingId))
      ) {
        keptRefs.add(ref);
      }
    }
  }

  // Patient sits at center (0, 0); all other resources radiate outward in elliptical concentric rings.
  const patientRefs: string[] = [];
  const spokeRefs: string[] = [];
  for (const ref of keptRefs) {
    if (refToResource.get(ref)?.resourceType === "Patient") {
      patientRefs.push(ref);
    } else {
      spokeRefs.push(ref);
    }
  }

  // Order spokes deterministically: DocumentReference at top, then Condition, then Observation.
  const typeOrder: Record<string, number> = { DocumentReference: 0, Condition: 1, Observation: 2 };
  spokeRefs.sort((a, b) => {
    const ta = typeOrder[refToResource.get(a)?.resourceType ?? ""] ?? 9;
    const tb = typeOrder[refToResource.get(b)?.resourceType ?? ""] ?? 9;
    return ta !== tb ? ta - tb : a.localeCompare(b);
  });

  const positionOf = new Map<string, { x: number; y: number }>();
  const targetPosOf = new Map<string, Position>();

  patientRefs.forEach((ref, i) => {
    positionOf.set(ref, { x: 0, y: i * 90 });
  });

  const ringCapacity = 10;
  spokeRefs.forEach((ref, idx) => {
    const ringIdx = Math.floor(idx / ringCapacity);
    const ringStart = ringIdx * ringCapacity;
    const countInRing = Math.min(ringCapacity, spokeRefs.length - ringStart);
    const posInRing = idx - ringStart;
    // Start at -90 deg (12 o'clock) and distribute clockwise; stagger outer rings slightly.
    const angle = -Math.PI / 2 + (2 * Math.PI * posInRing) / Math.max(1, countInRing) + ringIdx * 0.25;
    const radiusX = 320 + ringIdx * 250;
    const radiusY = 210 + ringIdx * 170;
    positionOf.set(ref, {
      x: Math.round(radiusX * Math.cos(angle)),
      y: Math.round(radiusY * Math.sin(angle)),
    });
    targetPosOf.set(ref, inwardHandlePosition(angle));
  });

  const nodes: Node<FhirGraphNodeData>[] = Array.from(keptRefs).map((ref) => {
    const r = refToResource.get(ref)!;
    const meta = refToMeta.get(ref);
    const finding = meta?.findingId ? findingById.get(meta.findingId) : undefined;
    const { title, subtitle } = resourceDisplay(r, finding);
    const isPatient = r.resourceType === "Patient";
    const isSelected =
      (isPatient && options.patientSelected) ||
      Boolean(meta?.findingId && options.selectedFindingIds.has(meta.findingId));
    const palette = TYPE_COLORS[r.resourceType] ?? { bg: "#f8fafc", border: "#64748b", text: "#0f172a" };

    return {
      id: ref,
      position: positionOf.get(ref) ?? { x: 0, y: 0 },
      targetPosition: isPatient ? Position.Top : targetPosOf.get(ref),
      sourcePosition: isPatient ? Position.Bottom : targetPosOf.get(ref),
      data: {
        ref,
        resourceType: r.resourceType,
        title,
        subtitle,
        findingId: meta?.findingId,
        page: meta?.page,
        selected: isSelected,
        resource: r,
        label: `${title} (${subtitle})`,
      },
      style: {
        background: palette.bg,
        color: palette.text,
        border: isSelected ? "2.5px solid #2563eb" : `${isPatient ? 2.5 : 1.5}px solid ${palette.border}`,
        borderRadius: isPatient ? 999 : 8,
        padding: isPatient ? "10px 18px" : "6px 10px",
        fontSize: isPatient ? 13 : 12,
        fontWeight: isPatient || isSelected ? 700 : 500,
        width: isPatient ? 220 : 205,
        textAlign: "center",
        boxShadow: isSelected
          ? "0 0 0 3px rgba(37,99,235,0.22)"
          : isPatient
            ? "0 4px 12px rgba(16,185,129,0.22)"
            : "0 1px 3px rgba(15,23,42,0.08)",
      },
    };
  });

  const edges: Edge[] = allEdges
    .filter((e) => keptRefs.has(e.source) && keptRefs.has(e.target))
    .map((e, idx) => {
      const targetFid = refToMeta.get(e.target)?.findingId;
      const sourceFid = refToMeta.get(e.source)?.findingId;
      const isHighlighted =
        options.selectedFindingIds.size > 0 &&
        Boolean(
          (targetFid && options.selectedFindingIds.has(targetFid)) ||
            (sourceFid && options.selectedFindingIds.has(sourceFid)),
        );
      return {
        id: `e-${idx}-${e.source}-${e.target}-${e.label}`,
        source: e.source,
        target: e.target,
        label: e.label,
        type: e.secondary ? "smoothstep" : "straight",
        animated: isHighlighted,
        markerEnd: { type: MarkerType.ArrowClosed, width: 14, height: 14 },
        style: e.secondary
          ? { stroke: "#cbd5e1", strokeWidth: 1, strokeDasharray: "4 3" }
          : { stroke: isHighlighted ? "#2563eb" : "#64748b", strokeWidth: isHighlighted ? 2.2 : 1.5 },
        labelStyle: { fontSize: 10, fill: e.secondary ? "#94a3b8" : "#334155" },
      };
    });

  return { nodes, edges, totalResources: nonProv.length };
}

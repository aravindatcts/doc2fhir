import { requestJson } from "../../shared/api/http";

export type Decision = "accept" | "reject";

interface ReviewRevision {
  findings_revision: string;
  revision: number;
}

interface ReviewItem {
  finding_id: string;
  can_accept: boolean;
  decision: { decision: Decision; reason: string } | null;
}

interface ReviewState extends ReviewRevision {
  items: ReviewItem[];
}

export type ExportArtifact = "bundle" | "conversion_report";

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function parseState(value: unknown): ReviewState {
  if (!isObject(value) || typeof value.findings_revision !== "string" ||
      typeof value.revision !== "number" || !Number.isSafeInteger(value.revision) ||
      value.revision < 0 || !Array.isArray(value.items)) {
    throw new Error("Invalid laboratory review response.");
  }
  const items = value.items.map((item: unknown): ReviewItem => {
    if (!isObject(item) || typeof item.finding_id !== "string" || typeof item.can_accept !== "boolean") {
      throw new Error("Invalid laboratory review item.");
    }
    const { finding_id, can_accept, decision } = item;
    if (decision === null) return { finding_id, can_accept, decision };
    if (!isObject(decision) || (decision.decision !== "accept" && decision.decision !== "reject") ||
        typeof decision.reason !== "string") {
      throw new Error("Invalid laboratory review decision.");
    }
    return { finding_id, can_accept, decision: { decision: decision.decision, reason: decision.reason } };
  });
  return { findings_revision: value.findings_revision, revision: value.revision, items };
}

function path(runId: string) {
  return `/api/runs/${encodeURIComponent(runId)}/review`;
}

export function loadReview(runId: string, token?: string | null) {
  return requestJson(path(runId), undefined, parseState, "Load laboratory review", token);
}

export function saveDecision(runId: string, current: ReviewRevision, findingId: string, decision: Decision, reason: string, token?: string | null) {
  return requestJson(`${path(runId)}/${encodeURIComponent(findingId)}`, {
    method: "PUT", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ findings_revision: current.findings_revision, revision: current.revision, decision, reason }),
  }, parseState, "Save decision", token);
}

export function getReviewedArtifact(runId: string, current: ReviewRevision, artifact: ExportArtifact, token?: string | null) {
  return requestJson(`${path(runId)}/export`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ findings_revision: current.findings_revision, revision: current.revision }),
  }, (value) => {
    if (!isObject(value) || !isObject(value[artifact])) throw new Error("Invalid reviewed export.");
    return value[artifact];
  }, "Export review", token);
}

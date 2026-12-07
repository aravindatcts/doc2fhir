import { useId, useState } from "react";
import type { Finding } from "../../types/contracts";
import { getReviewedArtifact, loadReview, saveDecision, type Decision, type ExportArtifact } from "./api";

interface ReviewPanelProps {
  runId: string;
  token?: string | null;
  findings: Finding[];
  onSelect: (finding: Finding) => void;
}

export function ReviewPanel({ runId, token, findings, onSelect }: ReviewPanelProps) {
  const reasonId = useId();
  const [review, setReview] = useState<Awaited<ReturnType<typeof loadReview>> | null>(null);
  const [active, setActive] = useState<string | null>(null);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const item = review?.items.find(({ finding_id }) => finding_id === active);

  async function perform(action: () => Promise<void>) {
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Laboratory review failed.");
    } finally {
      setBusy(false);
    }
  }

  function decide(decision: Decision) {
    if (!review || !item || !reason.trim()) return;
    void perform(async () => {
      setReview(await saveDecision(runId, review, item.finding_id, decision, reason.trim(), token));
      setReason("");
    });
  }

  function download(artifact: ExportArtifact) {
    if (!review) return;
    void perform(async () => {
      const data = await getReviewedArtifact(runId, review, artifact, token);
      const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }));
      const link = document.createElement("a");
      link.href = url;
      link.download = `${runId}.review-${review.findings_revision.slice(0, 12)}-${review.revision}.${artifact}.json`;
      link.click();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    });
  }

  return (
    <section className="review-panel" aria-label="Laboratory review">
      <button type="button" disabled={busy} onClick={() => void perform(async () => setReview(await loadReview(runId, token)))}>
        {review ? "Refresh laboratory review" : "Review laboratory findings"}
      </button>
      {error && <p role="alert">{error}</p>}
      {review && <>
        {review.items.length === 0 ? <p>No laboratory findings are awaiting review.</p> : (
          <ul>
            {review.items.map((row) => {
              const finding = findings.find((candidate) => candidate.finding_id === row.finding_id);
              if (!finding) return null;
              return <li key={row.finding_id}>
                <button type="button" aria-pressed={row.finding_id === active} disabled={busy} onClick={() => {
                  setActive(row.finding_id);
                  setReason("");
                  onSelect(finding);
                }}>{finding.label}</button>
                {row.decision && <span>{row.decision.decision === "accept" ? "Accepted" : "Rejected"} · {row.decision.reason}</span>}
              </li>;
            })}
          </ul>
        )}
        {item && <div className="review-actions">
          <label htmlFor={reasonId}>Decision reason</label>
          <input id={reasonId} value={reason} maxLength={500} onChange={(event) => setReason(event.target.value)} />
          <button type="button" disabled={busy || !reason.trim() || !item.can_accept} onClick={() => decide("accept")}>Accept</button>
          <button type="button" disabled={busy || !reason.trim()} onClick={() => decide("reject")}>Reject</button>
          {!item.can_accept && <span>This finding can only be rejected.</span>}
        </div>}
        <div className="review-actions">
          <button type="button" disabled={busy} onClick={() => download("bundle")}>Download reviewed FHIR</button>
          <button type="button" disabled={busy} onClick={() => download("conversion_report")}>Download conversion report</button>
        </div>
      </>}
    </section>
  );
}

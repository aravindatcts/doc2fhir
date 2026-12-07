import type { ClinicalSummary, TimelineEvent } from "../types/contracts";

interface ClinicalCoursePanelProps {
  summary: ClinicalSummary | null;
  loading: boolean;
  error: string | null;
  /** Timeline events by id, so each sentence's cited events can be shown and selected. */
  eventsById: Map<string, TimelineEvent>;
  selectedEventId: string | null;
  onSelectEvent: (event: TimelineEvent) => void;
  onGenerate: () => void;
}

const STATUS_TEXT: Record<ClinicalSummary["status"], string> = {
  ok: "",
  no_grounded_sentences: "The model wrote no sentence that passed the checks.",
  model_error: "The summary model could not be reached or failed.",
  model_output_not_parsed: "The model's answer was not in the expected format; nothing is shown.",
  no_events: "The timeline has no events to summarise.",
};

const REASON_TEXT: Record<string, (detail: string) => string> = {
  number_not_in_cited_events: (d) => `the number ${d} is not in the cited events`,
  time_not_in_cited_events: (d) => `the time ${d} is not in the cited events`,
  date_not_in_cited_events: (d) => `the date ${d} is not in the cited events`,
  concept_not_in_cited_events: (d) => `“${d}” is not in the cited events`,
  unknown_event: (d) => `cites ${d}, which is not a timeline event`,
  too_many_cited_events: () => "cites too many events to check",
  no_cited_events: () => "cites no event",
  empty_sentence: () => "empty sentence",
};

export function summaryReasonText(reason: string): string {
  const i = reason.indexOf(":");
  const code = i < 0 ? reason : reason.slice(0, i);
  const detail = i < 0 ? "" : reason.slice(i + 1);
  return REASON_TEXT[code]?.(detail) ?? reason;
}

function shortEvent(e: TimelineEvent): string {
  const value = e.value !== null && e.value !== undefined ? ` ${e.value}${e.unit ? ` ${e.unit}` : ""}` : "";
  return `${e.label}${value}`;
}

/**
 * Clinical course written by a language model from the timeline events only (decision 0008). Only sentences
 * that passed the server's checks are shown as the summary; each cites its events, which select the event
 * (and its page highlight). Rejected sentences stay visible, with their reasons, behind a disclosure.
 */
export function ClinicalCoursePanel({
  summary,
  loading,
  error,
  eventsById,
  selectedEventId,
  onSelectEvent,
  onGenerate,
}: ClinicalCoursePanelProps) {
  const accepted = summary?.sentences.filter((s) => s.accepted) ?? [];
  const rejected = summary?.sentences.filter((s) => !s.accepted) ?? [];
  return (
    <div className="clinical-course" data-testid="clinical-course">
      <div className="clinical-course-head">
        <button
          type="button"
          className="secondary-btn small-btn"
          onClick={onGenerate}
          disabled={loading}
          data-testid="clinical-course-generate"
        >
          {loading ? "Writing…" : summary ? "Write again" : "Write clinical course"}
        </button>
        {summary && (
          <span className="muted clinical-course-meta">
            {summary.model ?? "model"} · {summary.accepted} accepted, {summary.rejected} rejected ·{" "}
            {summary.events_in_prompt} events sent
          </span>
        )}
      </div>
      {error && (
        <div className="timeline-error" role="alert">
          {error}
        </div>
      )}
      {!summary && !loading && !error && (
        <p className="muted set-aside-note">
          A language model writes a short course from this timeline's events only. Every sentence is checked
          against the events it cites; sentences that fail are not shown as the summary.
        </p>
      )}
      {loading && <p className="muted set-aside-note">The summary model is writing; this can take minutes.</p>}
      {summary && (
        <>
          <p className="clinical-course-notice" role="note">
            {summary.notice}
          </p>
          {summary.status !== "ok" && (
            <p className="timeline-error" data-testid="clinical-course-status">
              {STATUS_TEXT[summary.status]}
              {summary.error && <span className="muted"> ({summary.error})</span>}
            </p>
          )}
          {accepted.length > 0 && (
            <ol className="clinical-course-sentences" data-testid="clinical-course-sentences">
              {accepted.map((s, i) => (
                <li key={i}>
                  {s.text}{" "}
                  <span className="event-chips">
                    {s.event_ids.map((id) => {
                      const ev = eventsById.get(id);
                      return (
                        <button
                          key={id}
                          type="button"
                          className={`chip event-chip${id === selectedEventId ? " is-on" : ""}`}
                          disabled={!ev}
                          title={ev ? `${shortEvent(ev)} (${id})` : `${id}: not on this timeline any more`}
                          onClick={() => ev && onSelectEvent(ev)}
                        >
                          {ev ? shortEvent(ev) : id}
                        </button>
                      );
                    })}
                  </span>
                </li>
              ))}
            </ol>
          )}
          {rejected.length > 0 && (
            <details className="clinical-course-rejected" data-testid="clinical-course-rejected">
              <summary>Rejected sentences ({rejected.length})</summary>
              <ul>
                {rejected.map((s, i) => (
                  <li key={i}>
                    <s>{s.text}</s>
                    <div className="event-reason">{s.reasons.map(summaryReasonText).join("; ")}</div>
                  </li>
                ))}
              </ul>
            </details>
          )}
        </>
      )}
    </div>
  );
}

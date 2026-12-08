import { useMemo } from "react";
import { SofaChartPanel } from "../features/sofa/components/SofaChartPanel";
import type { SofaState } from "../features/sofa/hooks/useSofa";
import type { PatientContext, TimelineEvent, TimelineResponse } from "../types/contracts";
import { KeyClinicalSignalsRow } from "./KeyClinicalSignalsRow";
import { PatientHeaderCard } from "./PatientHeaderCard";

interface ClinicalDecisionPaneProps {
  patient: PatientContext | null;
  timeline: TimelineResponse | null;
  sofa: SofaState;
  heldCount: number;
  selectedEventId: string | null;
  onSelectEvent: (event: TimelineEvent) => void;
  onViewAllTrends: () => void;
  onOpenReviewQueue: () => void;
}

export function ClinicalDecisionPane({
  patient,
  timeline,
  sofa,
  heldCount,
  selectedEventId,
  onSelectEvent,
  onViewAllTrends,
  onOpenReviewQueue,
}: ClinicalDecisionPaneProps) {
  const eventsById = useMemo(
    () =>
      new Map(
        (timeline
          ? [
              ...timeline.days.flatMap((d) => d.events),
              ...timeline.undated,
              ...timeline.superseded,
              ...(timeline.review ?? []),
            ]
          : []
        ).map((e) => [e.id, e] as const),
      ),
    [timeline],
  );

  const selectByResourceId = (resourceId: string) => {
    const ev = eventsById.get(resourceId);
    if (ev) onSelectEvent(ev);
  };

  return (
    <section
      className="decision-pane"
      aria-label="Clinical Decision Workspace"
      data-testid="clinical-decision-pane"
    >
      <PatientHeaderCard patient={patient} timeline={timeline} sofaReport={sofa.report} />

      <SofaChartPanel
        sofa={sofa}
        selectedEventId={selectedEventId}
        onSelectResourceId={selectByResourceId}
      />

      {timeline && (
        <KeyClinicalSignalsRow
          series={timeline.series}
          eventsById={eventsById}
          onSelectEvent={onSelectEvent}
          onViewAllTrends={onViewAllTrends}
        />
      )}

      {heldCount > 0 && (
        <article className="m3-card review-callout-card" data-testid="decision-review-callout">
          <div className="review-callout-left">
            <h2 className="m3-title-md">Awaiting Clinical Review</h2>
            <p className="m3-body-sm m3-muted">
              {heldCount} extracted candidate {heldCount === 1 ? "finding" : "findings"} held for review before export.
            </p>
          </div>
          <button type="button" className="m3-primary-pill" onClick={onOpenReviewQueue}>
            Open Review Queue →
          </button>
        </article>
      )}
    </section>
  );
}

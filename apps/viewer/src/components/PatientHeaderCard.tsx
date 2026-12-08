import { CheckCircleIcon, WarningIcon } from "../shared/ui/Icons";
import type { PatientContext, SofaReport, TimelineResponse } from "../types/contracts";

interface PatientHeaderCardProps {
  patient: PatientContext | null;
  timeline: TimelineResponse | null;
  sofaReport: SofaReport | null;
}

export function PatientHeaderCard({ patient, timeline, sofaReport }: PatientHeaderCardProps) {
  const name =
    timeline?.patient?.name ??
    sofaReport?.patient?.name ??
    patient?.name ??
    "Patient Record";
  const mrn = timeline?.patient?.mrn ?? sofaReport?.patient?.mrn ?? patient?.mrn ?? null;
  const dob =
    timeline?.patient?.birth_date ??
    sofaReport?.patient?.birth_date ??
    patient?.birth_date ??
    null;

  const dayCount = timeline?.days.length ?? sofaReport?.days.length ?? 0;
  const start = timeline?.range.start ?? sofaReport?.days[0]?.date ?? null;
  const end =
    timeline?.range.end ??
    (sofaReport && sofaReport.days.length > 0
      ? sofaReport.days[sofaReport.days.length - 1]?.date ?? null
      : null);

  const serverStatus = timeline?.sources.fhir_server.status ?? sofaReport?.fhir_server.status ?? "disabled";
  const serverResources = timeline?.sources.fhir_server.resources ?? sofaReport?.fhir_server.resources ?? 0;
  const runResources = timeline?.sources.run.resources ?? 0;

  return (
    <article className="m3-card patient-header-card" data-testid="patient-header-card">
      <div className="patient-header-info">
        <div className="patient-header-row">
          <h1 className="m3-headline-lg">{name}</h1>
          {(mrn || dob) && (
            <span className="m3-mono-sm m3-muted tabular-nums">
              {mrn ? `MRN ${mrn}` : ""}
              {mrn && dob ? " · " : ""}
              {dob ? `DOB ${dob}` : ""}
            </span>
          )}
        </div>
        {(start || dayCount > 0) && (
          <p className="m3-body-sm m3-muted tabular-nums">
            {start && end && start !== end ? `${start} → ${end}` : start ?? ""}
            {dayCount > 0 ? `${start ? " · " : ""}${dayCount}-day encounter` : ""}
          </p>
        )}
      </div>

      <div className="patient-header-badges">
        {sofaReport?.any_sepsis3_alert && (
          <span className="m3-badge m3-badge-error" role="status" data-testid="header-sepsis3-badge">
            <WarningIcon />
            <span>Sepsis-3 Alert (Δ ≥ 2)</span>
          </span>
        )}
        {serverStatus === "ok" ? (
          <span className="m3-badge m3-badge-success tabular-nums" role="status">
            <CheckCircleIcon />
            <span>
              {runResources > 0
                ? `${serverResources} / ${runResources} FHIR Synced`
                : `${serverResources} FHIR Synced`}
            </span>
          </span>
        ) : (
          <span className="m3-badge m3-badge-primary" role="status">
            FHIR: {serverStatus}
          </span>
        )}
      </div>
    </article>
  );
}

export const SERVER_STATUS_TEXT: Record<string, string> = {
  ok: "read",
  disabled: "not configured",
  not_queried: "not queried (no patient)",
  patient_not_on_server: "patient not on server",
  unavailable: "unavailable",
};

const REASON_TEXT: Record<string, string> = {
  no_time_in_source: "No date or time in the source",
  same_document_not_in_this_run: "From an earlier extraction of this PDF; not in this run",
  concept_not_in_catalog: "Not in the terminology catalog, so not coded",
  llm_only: "Found by the language model only; not confirmed by the rules",
  dose_not_stated: "No dose stated",
  no_time: "No date or time in the source",
};

const REASON_PREFIX_TEXT: Record<string, string> = {
  unsupported_resource_type: "Unsupported resource type",
  medication_not_administered: "Not documented as given",
  procedure_not_performed: "Not documented as performed",
  status_not_in_source: "Status not stated in the sentence",
  channel_conflict: "The rules and the language model disagree",
};

/** Plain words for a reason code; the code itself is kept (after the words) so it can be looked up. */
export function reasonText(reason: string): string {
  return reason
    .split(";")
    .map((part) => {
      const r = part.trim();
      const exact = REASON_TEXT[r];
      if (exact) return exact;
      const i = r.indexOf(":");
      const prefix = i > 0 ? REASON_PREFIX_TEXT[r.slice(0, i)] : undefined;
      if (prefix) return `${prefix} (${r.slice(i + 1)})`;
      return r;
    })
    .join("; ");
}

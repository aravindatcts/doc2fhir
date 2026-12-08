import type { WorkspaceView } from "../components/TopBar";

export function initialRunIdFromUrl(): string | null {
  const params = new URLSearchParams(window.location.search);
  return params.get("run");
}

export function setRunIdInUrl(runId: string | null): void {
  const url = new URL(window.location.href);
  if (runId) {
    url.searchParams.set("run", runId);
  } else {
    url.searchParams.delete("run");
    url.searchParams.delete("view");
  }
  window.history.replaceState({}, "", url.toString());
}

export function initialViewFromUrl(): WorkspaceView {
  const raw = new URLSearchParams(window.location.search).get("view");
  if (raw === "timeline" || raw === "fhir" || raw === "decision" || raw === "extracted") {
    return raw;
  }
  if (raw === "document") return "extracted";
  return "decision";
}

export function setViewInUrl(view: WorkspaceView): void {
  const url = new URL(window.location.href);
  if (view === "decision") {
    url.searchParams.delete("view");
  } else {
    url.searchParams.set("view", view);
  }
  window.history.replaceState({}, "", url.toString());
}

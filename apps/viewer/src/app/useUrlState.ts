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
  return new URLSearchParams(window.location.search).get("view") === "timeline"
    ? "timeline"
    : "document";
}

export function setViewInUrl(view: WorkspaceView): void {
  const url = new URL(window.location.href);
  if (view === "timeline") {
    url.searchParams.set("view", "timeline");
  } else {
    url.searchParams.delete("view");
  }
  window.history.replaceState({}, "", url.toString());
}

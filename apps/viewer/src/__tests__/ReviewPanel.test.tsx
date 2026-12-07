import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ReviewPanel } from "../features/review/ReviewPanel";
import type { Finding } from "../types/contracts";

const finding: Finding = {
  finding_id: "lab-1", kind: "lab", label: "Lactate", status: "needs_review", citations: [], status_reason: "llm_only",
  polarity: "affirmed", experiencer: "patient", certainty: "certain", reconciliation_status: "llm_only_grounded", attributes: {},
};

describe("laboratory review", () => {
  it("selects evidence and saves against the loaded revision", async () => {
    const review = { findings_revision: "a".repeat(64), revision: 0, items: [{ finding_id: finding.finding_id, can_accept: true, decision: null }] };
    const api = vi.fn<typeof fetch>()
      .mockResolvedValueOnce(Response.json(review))
      .mockResolvedValueOnce(Response.json({ ...review, revision: 1, items: [{ ...review.items[0], decision: { decision: "accept", reason: "Checked PDF" } }] }));
    vi.stubGlobal("fetch", api);
    const select = vi.fn();
    try {
      render(<ReviewPanel runId="test" findings={[finding]} onSelect={select} />);
      fireEvent.click(screen.getByRole("button", { name: "Review laboratory findings" }));
      fireEvent.click(await screen.findByRole("button", { name: "Lactate" }));
      expect(select).toHaveBeenCalledWith(finding);
      fireEvent.change(screen.getByLabelText("Decision reason"), { target: { value: "Checked PDF" } });
      fireEvent.click(screen.getByRole("button", { name: "Accept" }));
      await screen.findByText("Accepted · Checked PDF");
      await waitFor(() => expect(api).toHaveBeenCalledTimes(2));
      expect(api.mock.calls[1]?.[0]).toBe("/api/runs/test/review/lab-1");
      expect(api.mock.calls[1]?.[1]).toMatchObject({ method: "PUT", body: JSON.stringify({ findings_revision: review.findings_revision, revision: 0, decision: "accept", reason: "Checked PDF" }) });
    } finally {
      vi.unstubAllGlobals();
    }
  });
});

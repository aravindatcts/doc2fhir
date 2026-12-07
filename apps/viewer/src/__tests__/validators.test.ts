import { describe, expect, it } from "vitest";
import {
  parseClinicalSummary,
  parseRunListResponse,
  parseRunResponse,
  parseTimelineResponse,
} from "../shared/api/validators";

describe("API runtime payload validators", () => {
  it("accepts valid run responses and rejects malformed payloads", () => {
    const valid = parseRunResponse({
      run_id: "abc123",
      filename: "chart.pdf",
      status: "uploaded",
      message: "Ready",
      pdf_url: "/api/runs/abc123/pdf",
    });
    expect(valid.run_id).toBe("abc123");

    expect(() => parseRunResponse(null)).toThrow(/Invalid run payload/);
    expect(() => parseRunResponse({ run_id: "x", status: "bogus" })).toThrow(/Invalid run payload/);
    expect(() => parseRunListResponse({ runs: "not-an-array" })).toThrow(/Invalid runs list/);
  });

  it("rejects malformed timeline and clinical summary payloads", () => {
    expect(() => parseTimelineResponse({ run_id: "r1" })).toThrow(/Invalid timeline payload/);
    expect(() => parseClinicalSummary({ run_id: "r1", status: "unknown", sentences: [] })).toThrow(
      /Invalid clinical summary payload/,
    );
  });
});

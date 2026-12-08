import { describe, expect, it } from "vitest";
import {
  parseClinicalSummary,
  parseRunListResponse,
  parseRunResponse,
  parseSofaReport,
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

  it("validates SOFA reports and rejects malformed payloads", () => {
    const valid = parseSofaReport({
      schema_version: "1.0.0",
      guideline: "sofa-1996-sepsis3",
      baseline_mode: "first_day",
      baseline_score: 2,
      source_mode: "combined",
      allow_spo2_fallback: false,
      assume_room_air_fio2: false,
      computed_at: "2026-11-10T00:00:00Z",
      patient: { id: "pat-1", mrn: "SYN-1", name: "Test, Patient", birth_date: null },
      fhir_server: {
        status: "ok",
        base_url: "http://localhost:8080/fhir",
        resources: 4,
        truncated: false,
        error: null,
        fetched_at: "2026-11-10T00:00:00Z",
      },
      days: [],
      max_total_score: null,
      any_sepsis3_alert: false,
      issues: [],
      notice: "Deterministic SOFA",
    });
    expect(valid.guideline).toBe("sofa-1996-sepsis3");

    expect(() => parseSofaReport({ guideline: "bogus" })).toThrow(/Invalid SOFA report payload/);
    expect(() => parseSofaReport(null)).toThrow(/Invalid SOFA report payload/);
  });
});

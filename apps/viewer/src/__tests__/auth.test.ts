import { afterEach, describe, expect, it, vi } from "vitest";
import { listRuns } from "../api/client";
import { apiAuthorization } from "../shared/api/http";

afterEach(() => vi.unstubAllGlobals());

describe("viewer bearer token", () => {
  it("uses the supplied token for API requests and same-origin PDF reads", async () => {
    const fetcher = vi.fn<typeof fetch>().mockResolvedValue(Response.json({ runs: [] }));
    vi.stubGlobal("fetch", fetcher);
    await listRuns({ token: "local-test-token" });
    const headers = new Headers(fetcher.mock.calls[0]?.[1]?.headers);
    expect(headers.get("Authorization")).toBe("Bearer local-test-token");
    expect(apiAuthorization("/api/runs/local/pdf", "local-test-token")).toEqual({ Authorization: "Bearer local-test-token" });
    expect(apiAuthorization("https://example.com/api/runs/local/pdf", "local-test-token")).toEqual({});
    expect(apiAuthorization("/api/../assets/receipt.pdf", "local-test-token")).toEqual({});
  });
});

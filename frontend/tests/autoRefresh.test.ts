import { describe, expect, it } from "vitest";
import { hasMoreWork } from "../src/hooks/useAutoRefresh";
import type { RefreshResult } from "../src/types/api";

const base: RefreshResult = {
  starter_added: 0, refreshed: false, sources: 0, failed: 0, new_jobs: 0, remaining: 0,
  sources_total: 28, pending_analysis: 0, last_checked_at: null,
};

describe("hasMoreWork", () => {
  it("continues while sources are left over", () => {
    expect(hasMoreWork({ ...base, remaining: 3 })).toBe(true);
  });
  it("continues an analysis backlog only while it makes progress", () => {
    const m = { analyzed: 10, matched: 10, alerts: 0, failed: 0 };
    expect(hasMoreWork({ ...base, pending_analysis: 50, matching: m })).toBe(true);
    expect(hasMoreWork({ ...base, pending_analysis: 50, matching: { ...m, analyzed: 0, matched: 0 } })).toBe(false);
    expect(hasMoreWork({ ...base, pending_analysis: 50, matching: { ...m, analyzed: 0, matched: 0, failed: 3 } })).toBe(true);
    expect(hasMoreWork({ ...base, pending_analysis: 50 })).toBe(false);
  });
  it("stops when everything is done", () => {
    expect(hasMoreWork(base)).toBe(false);
    expect(hasMoreWork(undefined)).toBe(false);
  });
});

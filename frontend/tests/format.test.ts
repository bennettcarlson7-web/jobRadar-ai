import { describe, expect, it } from "vitest";
import { formatSalary, freshnessSummary, relativeTime } from "../src/services/format";
import { NOW, freshness } from "./fixtures";

describe("freshnessSummary", () => {
  it("uses the publication time when the source confirms it", () => {
    expect(freshnessSummary(freshness(), NOW)).toBe("Posted 1 hour ago (confirmed)");
  });

  it("labels medium-confidence publication times as likely", () => {
    expect(freshnessSummary(freshness({ published_confidence: "medium" }), NOW)).toBe("Posted 1 hour ago (likely)");
  });

  it("falls back to discovery time and says the publication time is missing", () => {
    const f = freshness({ published_at: null, published_confidence: "none", discovery_class: "new_unconfirmed" });
    expect(freshnessSummary(f, NOW)).toBe("First seen 55 min ago · publication time not provided");
  });

  it("does not trust low-confidence publication times", () => {
    expect(freshnessSummary(freshness({ published_confidence: "low" }), NOW)).toContain("publication time unreliable");
  });
});

describe("relativeTime", () => {
  it("handles missing values", () => {
    expect(relativeTime(null, NOW)).toBe("unknown");
  });
  it("formats days", () => {
    expect(relativeTime("2026-11-25T12:00:00Z", NOW)).toBe("3 days ago");
  });
});

describe("formatSalary", () => {
  it("formats ranges", () => {
    expect(formatSalary({ min: 150000, max: 190000, currency: "USD", interval: "year", text: null })).toBe("USD 150k–190k / year");
  });
  it("returns null without data", () => {
    expect(formatSalary({ min: null, max: null, currency: null, interval: null, text: null })).toBeNull();
  });
});

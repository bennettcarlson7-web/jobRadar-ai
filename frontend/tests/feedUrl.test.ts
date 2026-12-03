import { beforeEach, describe, expect, it } from "vitest";
import { DEFAULT_FILTERS, buildFeedQuery, filtersFromParams, filtersToParams, type FeedFilters } from "../src/features/feedFilters";
import { isNewSince, lastVisit, resetLastVisit } from "../src/services/lastVisit";

describe("feed filters in the address", () => {
  it("writes nothing for the defaults", () => {
    expect(filtersToParams(DEFAULT_FILTERS).toString()).toBe("");
    expect(filtersFromParams(new URLSearchParams())).toEqual({ filters: DEFAULT_FILTERS, page: 0 });
  });

  it("round-trips every filter and the page", () => {
    const f: FeedFilters = {
      q: "kafka & go",
      freshnessHours: 6,
      confirmedOnly: true,
      minFit: 70,
      priority: ["apply_now", "review"],
      workplace: ["remote"],
      location: "New York",
      salaryMin: 150000,
      bookmarked: true,
      includeIneligible: true,
      newOnly: true,
      otherTracks: true,
      sort: "published",
    };
    const url = filtersToParams(f, 3).toString();
    expect(url).toContain("page=4");
    expect(filtersFromParams(new URLSearchParams(url))).toEqual({ filters: f, page: 3 });
  });

  it("ignores junk in a hand-edited address", () => {
    const { filters, page } = filtersFromParams(new URLSearchParams("sort=bogus&page=-2&posted=abc&minfit="));
    expect(filters.sort).toBe(DEFAULT_FILTERS.sort);
    expect(filters.freshnessHours).toBeNull();
    expect(filters.minFit).toBeNull();
    expect(page).toBe(0);
  });

  it("asks for new-since counts, and filters only when 'new only' is on", () => {
    const at = "2026-12-01T10:00:00.000Z";
    const counted = new URLSearchParams(buildFeedQuery(DEFAULT_FILTERS, null, 0, 25, at).slice(1));
    expect(counted.get("count_new_since")).toBe(at);
    expect(counted.get("since")).toBeNull();
    const only = new URLSearchParams(buildFeedQuery({ ...DEFAULT_FILTERS, newOnly: true }, null, 0, 25, at).slice(1));
    expect(only.get("since")).toBe(at);
  });
});

describe("last visit", () => {
  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
    resetLastVisit();
  });

  it("marks nothing new on the very first visit, then uses the previous visit", () => {
    expect(lastVisit(new Date("2026-12-01T08:00:00Z"))).toBeNull();
    sessionStorage.clear(); // a new tab, later
    resetLastVisit();
    expect(lastVisit(new Date("2026-12-02T08:00:00Z"))).toBe("2026-12-01T08:00:00.000Z");
  });

  it("keeps the same reference time while browsing in one tab", () => {
    localStorage.setItem("jobradar.lastVisit", "2026-11-30T08:00:00.000Z");
    expect(lastVisit(new Date("2026-12-01T08:00:00Z"))).toBe("2026-11-30T08:00:00.000Z");
    resetLastVisit(); // a reload, ten minutes later
    expect(lastVisit(new Date("2026-12-01T08:10:00Z"))).toBe("2026-11-30T08:00:00.000Z");
  });

  it("compares first-seen times", () => {
    expect(isNewSince("2026-12-01T09:00:00Z", "2026-12-01T08:00:00.000Z")).toBe(true);
    expect(isNewSince("2026-12-01T07:00:00Z", "2026-12-01T08:00:00.000Z")).toBe(false);
    expect(isNewSince("2026-12-01T09:00:00Z", null)).toBe(false);
  });
});

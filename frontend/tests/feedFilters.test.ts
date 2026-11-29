import { describe, expect, it } from "vitest";
import { DEFAULT_FILTERS, activeFilterCount, buildFeedQuery } from "../src/features/feedFilters";

const params = (q: string) => new URLSearchParams(q.slice(1));

describe("buildFeedQuery", () => {
  it("sends only the candidate, sort and paging by default", () => {
    expect(buildFeedQuery(DEFAULT_FILTERS, 3)).toBe("?candidate_id=3&sort=priority&limit=25&offset=0");
  });

  it("maps every filter to the backend parameter names", () => {
    const q = params(
      buildFeedQuery(
        {
          ...DEFAULT_FILTERS,
          q: " kafka ",
          freshnessHours: 6,
          confirmedOnly: true,
          minFit: 70,
          priority: ["apply_now", "review"],
          workplace: ["remote"],
          location: "Europe",
          salaryMin: 120000,
          bookmarked: true,
          includeIneligible: true,
          sort: "published",
        },
        9,
        2,
      ),
    );
    expect(q.get("candidate_id")).toBe("9");
    expect(q.get("q")).toBe("kafka");
    expect(q.get("freshness_hours")).toBe("6");
    expect(q.get("confirmed_only")).toBe("true");
    expect(q.get("min_fit")).toBe("70");
    expect(q.getAll("priority")).toEqual(["apply_now", "review"]);
    expect(q.getAll("workplace")).toEqual(["remote"]);
    expect(q.get("location")).toBe("Europe");
    expect(q.get("salary_min")).toBe("120000");
    expect(q.get("bookmarked")).toBe("true");
    expect(q.get("include_ineligible")).toBe("true");
    expect(q.get("sort")).toBe("published");
    expect(q.get("offset")).toBe("50");
  });

  it("ignores confirmed-only without a freshness window", () => {
    expect(params(buildFeedQuery({ ...DEFAULT_FILTERS, confirmedOnly: true }, 1)).has("confirmed_only")).toBe(false);
  });

  it("keeps a minimum fit of zero", () => {
    expect(params(buildFeedQuery({ ...DEFAULT_FILTERS, minFit: 0 }, 1)).get("min_fit")).toBe("0");
  });

  it("counts active filters", () => {
    expect(activeFilterCount(DEFAULT_FILTERS)).toBe(0);
    expect(activeFilterCount({ ...DEFAULT_FILTERS, q: "go", workplace: ["remote"] })).toBe(2);
  });
});

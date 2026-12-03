import { beforeEach, describe, expect, it } from "vitest";
import { reviewNeighbours, setReviewQueue } from "../src/features/reviewQueue";

describe("review queue", () => {
  beforeEach(() => sessionStorage.clear());

  it("finds the previous and next job in the list you came from", () => {
    setReviewQueue([5, 9, 2], "/jobs?q=go");
    expect(reviewNeighbours(9)).toEqual({ prev: 5, next: 2, position: 2, total: 3, from: "/jobs?q=go" });
    expect(reviewNeighbours(2).next).toBeNull();
  });

  it("offers nothing for a job outside the list", () => {
    setReviewQueue([1], "/");
    expect(reviewNeighbours(7)).toEqual({ prev: null, next: null, position: 0, total: 0, from: null });
  });
});

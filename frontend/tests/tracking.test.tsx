import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import { KANBAN, STATUS_LABELS, StatusBadge, phaseOf } from "../src/components/teamUi";
import { eventLabel } from "../src/types/tracking";
import { rateText } from "../src/pages/TrackingPage";

describe("tracking status model in the UI", () => {
  it("has the 14 tracking states", () => {
    expect(Object.keys(STATUS_LABELS)).toEqual([
      "draft", "ready_to_apply", "submitted", "confirmed", "recruiter_response", "screening_requested",
      "interview_scheduled", "technical_assessment", "technical_interview", "final_interview", "offer_received",
      "rejected", "withdrawn", "closed",
    ]);
  });

  it("shows the draft stage while a draft, otherwise the status", () => {
    expect(phaseOf({ status: "draft", draft_stage: "awaiting_review" })).toBe("awaiting_review");
    expect(phaseOf({ status: "draft", draft_stage: null })).toBe("shortlisted");
    expect(phaseOf({ status: "confirmed", draft_stage: null })).toBe("confirmed");
    expect(phaseOf({ status: "draft", phase: "preparing" })).toBe("preparing");
  });

  it("places every status and draft stage in exactly one Kanban column", () => {
    const all = [...Object.keys(STATUS_LABELS).filter((s) => s !== "draft"), "shortlisted", "preparing", "awaiting_review"];
    for (const s of all) expect(KANBAN.filter((c) => c.statuses.includes(s)).length).toBe(1);
  });

  it("labels badges and events readably", () => {
    render(<StatusBadge status="offer_received" />);
    expect(screen.getByText("Offer received")).toBeTruthy();
    expect(eventLabel("application_confirmation")).toBe("Confirmation received");
    expect(eventLabel("interview_rescheduled")).toBe("Interview rescheduled");
  });

  it("shows missing rates as a dash, not zero", () => {
    expect(rateText({ value: null, n: 0, note: "No applications old enough" })).toBe("—");
    expect(rateText({ value: 0.25, n: 8, note: null })).toBe("25%");
  });
});

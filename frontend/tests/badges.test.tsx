import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";
import { EligibilityChecks, FitScore, MetricTile, DiscoveryBadge } from "../src/components/badges";
import { JobCard } from "../src/components/JobCard";
import { feedItem } from "./fixtures";

describe("MetricTile", () => {
  it("renders missing data as a dash with its explanation, never as zero", () => {
    render(<MetricTile label="New jobs today" metric={{ value: null, n: 0, note: "No successful collection runs today", unit: null }} />);
    expect(screen.getByTestId("metric-New jobs today")).toHaveTextContent("—");
    expect(screen.getByText("No successful collection runs today")).toBeInTheDocument();
  });

  it("renders a real zero as 0 without a no-data note", () => {
    render(<MetricTile label="Applications today" metric={{ value: 0, n: null, note: "should not show", unit: null }} />);
    expect(screen.getByTestId("metric-Applications today")).toHaveTextContent("0");
    expect(screen.queryByText("should not show")).not.toBeInTheDocument();
  });

  it("applies a formatter to real values", () => {
    render(<MetricTile label="Detection" metric={{ value: 8.4, n: 3, note: null, unit: "minutes" }} format={(v) => `${Math.round(v)} min`} />);
    expect(screen.getByTestId("metric-Detection")).toHaveTextContent("8 min");
  });
});

describe("FitScore", () => {
  it("shows a rounded percentage", () => {
    render(<FitScore score={85.6} />);
    expect(screen.getByText("86%")).toBeInTheDocument();
  });
  it("shows a dash when not scored", () => {
    render(<FitScore score={null} />);
    expect(screen.getByText("—")).toBeInTheDocument();
  });
});

describe("DiscoveryBadge", () => {
  it.each([
    ["new_confirmed", "New"],
    ["new_unconfirmed", "New (unconfirmed time)"],
    ["baseline", "Existing"],
    ["reposted", "Reposted"],
  ] as const)("labels %s as %s", (cls, label) => {
    render(<DiscoveryBadge value={cls} />);
    expect(screen.getByText(label)).toBeInTheDocument();
  });
});

describe("EligibilityChecks", () => {
  it("lists every check with its status", () => {
    render(
      <EligibilityChecks
        checks={[
          { check: "work_authorization", status: "pass", detail: "You are authorized to work in US", material: true },
          { check: "location", status: "unknown", detail: "Remote scope not stated", material: true },
          { check: "employment_type", status: "unknown", detail: "Employment type not stated", material: false },
          { check: "excluded_technology", status: "fail", detail: "Requires PHP", material: true },
        ]}
      />,
    );
    const items = screen.getAllByRole("listitem");
    expect(items).toHaveLength(4);
    expect(items.map((li) => li.getAttribute("data-status"))).toEqual(["pass", "unknown", "unknown", "fail"]);
    expect(screen.getByText(/Remote scope not stated/)).toBeInTheDocument();
    expect(screen.getByText("(informational)")).toBeInTheDocument();
  });

  it("says when no checks ran", () => {
    render(<EligibilityChecks checks={[]} />);
    expect(screen.getByText(/No eligibility checks/)).toBeInTheDocument();
  });
});

describe("JobCard", () => {
  it("labels synthetic demo jobs and opens apply links safely", () => {
    render(
      <MemoryRouter>
        <JobCard job={feedItem()} />
      </MemoryRouter>,
    );
    expect(screen.getByText("Synthetic demo")).toBeInTheDocument();
    expect(screen.getByText("Apply now")).toBeInTheDocument();
    expect(screen.getByText("New")).toBeInTheDocument();
    const apply = screen.getByRole("link", { name: /Apply ↗/ });
    expect(apply).toHaveAttribute("target", "_blank");
    expect(apply).toHaveAttribute("rel", "noopener noreferrer");
  });

  it("flags eligibility that needs verification", () => {
    const job = feedItem({ is_demo: false });
    job.match = { ...job.match!, eligibility: "needs_review" };
    render(
      <MemoryRouter>
        <JobCard job={job} />
      </MemoryRouter>,
    );
    expect(screen.getByText("Verify eligibility")).toBeInTheDocument();
    expect(screen.queryByText("Synthetic demo")).not.toBeInTheDocument();
  });
});
